"""Process a single approved candidate into requirements and baseline-tested tests."""

import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from task_factory.analysis import RepositoryIndex
from task_factory.baseline_recovery import BaselineRecovery
from task_factory.execution_budget import RunStop
from task_factory.feature_tests import (
    GeneratedTests,
    RepairScopeError,
    TestInspectionError,
    TestQualityReview,
    coverage_findings,
    generate_tests,
    inspect_repair,
    inspect_tests,
    quality_findings,
    repair_coverage,
    review_tests,
)
from task_factory.legacy_probe import (
    LegacyProbe,
    assertion_failures,
    observation_lines,
    verify_assertion_scope,
)
from task_factory.llm import (
    ChatModel,
    ModelError,
    ModelProviderError,
    ModelTransportError,
    StructuredModel,
    StructuredOutputError,
)
from task_factory.phase5_baseline import (
    BaselineEnvironmentError,
    BaselineRunner,
    DockerBaselineRunner,
    classify_baseline,
)
from task_factory.repository import RepositoryManager, verify_clean
from task_factory.requirements_writer import (
    FeatureRequirements,
    load_accepted,
    original_context,
    write_requirements,
)
from task_factory.test_repair import repair_tests


def _write(path: Path, data: object) -> None:
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def process_candidate(
    manager: RepositoryManager,
    directory: Path,
    candidate_id: str,
    model: StructuredModel,
    runner: BaselineRunner | None = None,
    *,
    max_repairs: int = 2,
    repository_index: RepositoryIndex | None = None,
    output_root: Path | None = None,
    recovered: BaselineRecovery | None = None,
    legacy_probe: Path | LegacyProbe | None = None,
) -> Path:
    if not 0 <= max_repairs <= MAX_TEST_REPAIRS:
        raise ValueError("Test repair limit must be between zero and two")
    pin = manager.require_baseline()
    candidate, review = load_accepted(directory, candidate_id, pin.base_commit)
    original_ids = json.loads(
        (manager.report.parent / "test_ids.json").read_text(encoding="utf-8")
    )["selected"]
    if manager.workspace.is_symlink():
        raise ValueError("The workspace directory cannot be a symlink")
    manager.workspace.mkdir(parents=True, exist_ok=True)
    output_root = output_root or manager.workspace
    output_root.mkdir(parents=True, exist_ok=True)
    output = Path(tempfile.mkdtemp(prefix=f"phase5-{candidate_id}-", dir=output_root))
    report = {
        "candidate_id": candidate_id,
        "base_commit": pin.base_commit,
        "passed": False,
    }
    if recovered is not None:
        report["recovered_from"] = str(recovered.source)
    stage = "repository context"
    try:
        index = repository_index or RepositoryIndex(manager.repo, pin.base_commit)
        if index.summary.base_commit != pin.base_commit:
            raise ValueError("Analysis does not match the pinned commit")
        context = original_context(index, candidate, review)
        stage = "requirements"
        requirements = (
            recovered.requirements
            if recovered is not None
            else write_requirements(model, candidate, review, pin.base_commit, context)
        )
        (output / "instruction.md").write_text(
            requirements.markdown(), encoding="utf-8"
        )
        stage = "test generation"
        suite = (
            recovered.suite
            if recovered is not None and recovered.suite is not None
            else generate_tests(model, requirements, context)
        )
        stage = "test quality"
        probe_evidence = None
        if legacy_probe is not None:
            stage = "cross-stage diagnosis"
            if recovered is None or recovered.suite is None or max_repairs == 0:
                raise ValueError(
                    "Legacy diagnosis requires saved tests and a repair budget"
                )
            probe = (
                LegacyProbe.model_validate_json(legacy_probe.read_bytes())
                if isinstance(legacy_probe, Path)
                else legacy_probe
            )
            assessment = TestQualityReview.model_validate(
                json.loads(
                    (recovered.source / "test_quality_review.json").read_bytes()
                )["assessment"]
            )
            if (
                not re.search(
                    rf"\b{re.escape(probe.keyword)}\b", requirements.public_api
                )
                or not any(
                    entry.criterion_number == probe.defect.criterion_number
                    and probe.defect.test in entry.tests
                    for entry in assessment.coverage
                )
                or probe.defect.category != "assertion"
                or probe.defect.fixture
                or probe.defect.allow_imports
            ):
                raise ValueError(
                    "Legacy diagnosis must target an approved test and criterion"
                )
            suite, probe_evidence = _repair_probed_test(
                manager, pin.base_commit, model, requirements, suite, output, probe
            )
            stage = "test quality"
        if (
            legacy_probe is None
            and recovered is not None
            and recovered.approved_quality is not None
        ):
            inspect_tests(suite)
            report["quality_reused"] = True
            test_file = output / "tests" / "test_feature.py"
            shutil.copytree(recovered.source / "tests", test_file.parent)
            if test_file.read_bytes() != suite.python_code.encode("utf-8"):
                raise ValueError(
                    "Saved approved tests differ from their reviewed attempt"
                )
            _write(
                output / "test_expectations.json",
                suite.model_dump(exclude={"python_code"}),
            )
            _write(output / "test_quality_review.json", recovered.approved_quality)
        else:
            suite, test_file = _validate_and_repair(
                model,
                requirements,
                context,
                suite,
                output,
                0 if legacy_probe else max_repairs,
                probe_evidence=probe_evidence,
                prior_review=(
                    recovered.repair_assessment
                    if recovered and not legacy_probe
                    else None
                ),
            )

        stage = "baseline execution"
        name = output.name + "-checkout"
        worktree = manager.create_candidate(name)
        try:
            verify_clean(worktree, pin.base_commit)
            runs = (runner or DockerBaselineRunner()).run(
                worktree, pin.base_commit, test_file, output
            )
            report.update(classify_baseline(runs, suite, original_ids))
            if not report["passed"]:
                report["stage"] = stage
        finally:
            manager.remove_candidate(name)
        if report["passed"]:
            for filename, key in (
                ("fail_to_pass.json", "fail_to_pass"),
                ("pass_to_pass.json", "pass_to_pass"),
                ("backward_compatibility.json", "backward_compatibility"),
            ):
                _write(output / filename, report[key])
    except RunStop as error:
        report.update(passed=False, stage=stage, error=error.reason)
        raise
    except (BaselineEnvironmentError, OSError, subprocess.SubprocessError) as error:
        report.update(passed=False, stage=stage, error=str(error))
        if stage in {"baseline execution", "cross-stage diagnosis"}:
            report["failure_category"] = "environment_failure"
    except ModelProviderError as error:
        report.update(
            passed=False, stage=stage, error=str(error), failure_category=error.category
        )
    except StructuredOutputError as error:
        report.update(
            passed=False,
            stage=stage,
            error=str(error),
            failure_category="structured_output_failure",
        )
    except ModelTransportError as error:
        report.update(
            passed=False,
            stage=stage,
            error=str(error),
            failure_category=error.category,
        )
    except (ModelError, ValueError) as error:
        report.update(passed=False, stage=stage, error=str(error))
    finally:
        _write(output / "baseline_report.json", report)
    return output


def _repair_probed_test(
    manager: RepositoryManager,
    commit: str,
    model: StructuredModel,
    requirements: FeatureRequirements,
    suite: GeneratedTests,
    output: Path,
    probe: LegacyProbe,
) -> tuple[GeneratedTests, dict]:
    _write(output / "legacy_probe.json", probe.model_dump())
    name = output.name + "-diagnostic"
    runner = DockerBaselineRunner()
    worktree = manager.create_candidate(name)
    try:

        def execute(candidate: GeneratedTests, label: str):
            evidence = output / label
            evidence.mkdir()
            source = evidence / "probe.py"
            source.write_text(probe.project(candidate), encoding="utf-8")
            run = runner.run_probe(worktree, commit, source, evidence)
            if set(run.names.values()) != {probe.defect.test}:
                raise ValueError("Legacy projection selected an unexpected test")
            return run

        original = execute(suite, "legacy-before")
        failed = assertion_failures(
            original, observation_lines=observation_lines(probe.project(suite), probe)
        )
        if not failed:
            raise ValueError("Pinned behavior did not corroborate the asserted defect")
        # The solution and its failure messages are deliberately absent here.
        evidence = {
            "repair_constraint": (
                "Change only the expected right-hand sides of existing equality "
                "assertions for these observations. Keep every other statement, "
                "assertion, and decorator unchanged. Use literals or existing "
                "literal constants in that test."
            ),
            "observations": probe.observations,
            "pinned_probe_outcomes": {node: original.outcomes[node] for node in failed},
        }
        if probe.paired:
            old_line, new_line = probe.legacy_text + "\n", probe.feature_text + "\n"
            evidence["repair_constraint"] = (
                "Insert an assignment named _legacy immediately before the feature "
                "invocation assignment. Copy that invocation exactly except omit "
                f"the keyword {probe.keyword}. For each incorrect approved equality "
                "replace only the right-hand side with the corresponding expression "
                f"_legacy.<attribute>.replace({old_line!r}, {new_line!r}). "
                "Keep all other statements, assertions, branches and decorators unchanged."
            )
        corrected = repair_tests(
            model,
            requirements,
            suite,
            [probe.defect],
            [evidence],
        )
        if corrected.expectations != suite.expectations:
            raise ValueError("Cross-stage repair must preserve baseline expectations")
        verify_assertion_scope(suite.python_code, corrected.python_code, probe)
        after = execute(corrected, "legacy-after")
        if after.selected != original.selected or assertion_failures(after):
            raise ValueError("Targeted repair did not verify against pinned behavior")
        attribution = {
            "category": "incorrect_test_expectation",
            "base_commit": commit,
            "test": probe.defect.test,
            "criterion": probe.defect.criterion_number,
            "legacy_projection": {
                "omitted_keyword": probe.keyword,
                "feature_value": probe.feature_text,
                "legacy_value": probe.legacy_text,
                "observations": probe.observations,
            },
            "pinned_failure": {
                node: next(
                    entry["message"]
                    for entry in original.outcomes[node]
                    if entry["outcome"] == "failed"
                )
                for node in failed
            },
            "pinned_cases_passing_after_correction": after.selected,
        }
        _write(output / "failure_attribution.json", attribution)
        return corrected, attribution
    finally:
        manager.remove_candidate(name)


MAX_TEST_REPAIRS = 2


def _validate_and_repair(
    model: StructuredModel,
    requirements: FeatureRequirements,
    context: list[dict],
    suite: GeneratedTests,
    output: Path,
    max_repairs: int,
    *,
    prior_review: TestQualityReview | None = None,
    probe_evidence: dict | None = None,
) -> tuple[GeneratedTests, Path]:
    # Structured-response retries are still owned by ChatModel. This budget counts
    # quality correction cycles, each with a bounded number of repair batches.
    budget = (
        min(max_repairs, model.settings.max_attempts - 1)
        if isinstance(model, ChatModel)
        else max_repairs
    )
    test_dir = output / "tests"
    test_dir.mkdir()
    test_file = test_dir / "test_feature.py"
    history = []
    reference = suite
    targets: set[str] = set()
    reference_reasons: list[str] = []
    defects = []
    transaction_error = None
    metadata_attempted = False
    for attempt in range(budget + 1):
        record = {"attempt": attempt + 1, "approved": False}
        attempt_dir = test_dir / f"attempt-{attempt + 1}"
        attempt_dir.mkdir()
        (attempt_dir / "test_feature.py").write_text(
            suite.python_code, encoding="utf-8"
        )
        _write(
            attempt_dir / "test_expectations.json",
            suite.model_dump(exclude={"python_code"}),
        )
        test_file.write_text(suite.python_code, encoding="utf-8")
        _write(
            output / "test_expectations.json", suite.model_dump(exclude={"python_code"})
        )
        assessment = None
        terminal_error = None
        scoped_failure = False
        metadata_only = False
        try:
            if transaction_error is not None:
                raise transaction_error
            if attempt:
                inspect_repair(reference, suite, targets)
            static_failure = None
            try:
                inspect_tests(suite)
            except TestInspectionError as error:
                if not error.review_scope:
                    raise
                static_failure = str(error)
            if attempt == 0 and prior_review is not None:
                # Replay the receipt-backed semantic verdict and recheck metadata.
                # Actual semantic defects still require repair and a fresh review.
                assessment = prior_review
                reasons = quality_findings(assessment) + coverage_findings(
                    requirements, suite, assessment
                )
                record["reused_repair_assessment"] = bool(assessment.defects)
                if not reasons:
                    record["revalidated_coverage_evidence"] = True
            else:
                if probe_evidence is None:
                    assessment, reasons = review_tests(model, requirements, suite)
                else:
                    assessment, reasons = review_tests(
                        model, requirements, suite, probe_evidence=probe_evidence
                    )
            defects = assessment.defects
            if static_failure:
                reasons.insert(0, static_failure)
            if reasons and not static_failure and not quality_findings(assessment):
                metadata_only = True
                required = set(range(1, len(requirements.acceptance_criteria) + 1))
                reported = {entry.criterion_number for entry in assessment.coverage}
                if required <= reported and not metadata_attempted and budget > 0:
                    metadata_attempted = True
                    record["repair_mode"] = "coverage_metadata"
                    record["original_coverage_errors"] = reasons
                    try:
                        assessment = repair_coverage(
                            model, requirements, suite, assessment, reasons
                        )
                    except RepairScopeError as error:
                        reasons = [*reasons, str(error)]
                    else:
                        reasons = coverage_findings(requirements, suite, assessment)
            targets = set(re.findall(r"\btest_\w+\b", "\n".join(reasons))) & {
                item.name for item in suite.expectations
            }
        except RepairScopeError as error:
            reasons = [*reference_reasons, str(error)]
            scoped_failure = True
        except TestInspectionError as error:
            reasons = [str(error)]
            targets = {error.test_name}
        except ValueError as error:
            reasons = [str(error)]
            targets = set()
        except RunStop as error:
            record.update(reasons=[error.reason], interrupted=True)
            history.append(record)
            _write(output / "test_quality_review.json", {**record, "attempts": history})
            raise
        except ModelError as error:
            reasons = [str(error)]
            terminal_error = error
        record.update(approved=not reasons, reasons=reasons)
        if assessment is not None:
            record["assessment"] = assessment.model_dump()
        history.append(record)
        _write(output / "test_quality_review.json", {**record, "attempts": history})
        if not reasons:
            return suite, test_file
        if terminal_error is not None:
            raise terminal_error
        if metadata_only or attempt == budget:
            raise ValueError(
                "Generated tests failed quality review: " + "; ".join(reasons)
            )
        if not scoped_failure:
            reference = suite
            reference_reasons = reasons
        try:
            transaction_error = None
            if defects:
                record["repair_mode"] = "targeted"
                suite = repair_tests(model, requirements, reference, defects, context)
                targets = {item.test for item in defects}
                _write(
                    output / "test_quality_review.json", {**record, "attempts": history}
                )
                continue
            suite = generate_tests(
                model,
                requirements,
                context,
                repair={
                    "suite": reference.model_dump(),
                    "reasons": reasons,
                    "target_tests": sorted(targets),
                },
            )
            if suite == reference:
                record["repair_error"] = (
                    "Regeneration returned unchanged tests and expectations"
                )
                _write(
                    output / "test_quality_review.json", {**record, "attempts": history}
                )
                raise ValueError(
                    "Generated tests failed quality review without repair progress: "
                    + "; ".join(reasons)
                )
        except (RepairScopeError, TestInspectionError, SyntaxError) as error:
            transaction_error = RepairScopeError(
                f"Targeted transaction rejected: {error}"
            )
            record["repair_error"] = str(transaction_error)
            _write(output / "test_quality_review.json", {**record, "attempts": history})
        except (ModelError, RunStop) as error:
            record["repair_error"] = str(error)
            _write(output / "test_quality_review.json", {**record, "attempts": history})
            if isinstance(
                error,
                (
                    ModelProviderError,
                    ModelTransportError,
                    StructuredOutputError,
                    RunStop,
                ),
            ):
                raise
            raise ValueError(
                "Generated tests failed quality review: "
                + "; ".join(reasons)
                + f"; correction call failed: {error}"
            ) from error
    raise AssertionError("Test quality budget must include the initial suite")
