"""Adapters from graph stages to the existing factory services."""

import json
import re
import subprocess
import sys
import tempfile
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

from pydantic import TypeAdapter

from task_factory.analysis import RepositoryIndex, RepositorySummary
from task_factory.baseline_recovery import (
    BaselineRecovery,
    load_recovery,
    read_requirements,
)
from task_factory.discovery import FeatureCandidate, generate_candidates
from task_factory.execution_budget import RunStop, bounded_timeout
from task_factory.factory_state import CandidateRef, RunOptions
from task_factory.feature_pipeline import UpstreamSnapshot
from task_factory.feature_review import FeatureReviewer, ReviewDecision
from task_factory.feature_tests import GeneratedTests, TestQualityReview
from task_factory.harbor_package import harbor_version, load_solution, package_task
from task_factory.harbor_validation import (
    Execution,
    ValidationReport,
    _docker,
    inspect_package,
    parse_trial,
    validate_task,
)
from task_factory.legacy_probe import infer_legacy_probe
from task_factory.llm import ModelError, StructuredModel
from task_factory.model_routing import ModelRouter, load_model
from task_factory.phase5 import process_candidate
from task_factory.phase6 import solve_candidate
from task_factory.repository import CLICK_URL, SHA, RepositoryManager, git
from task_factory.requirements_writer import load_accepted
from task_factory.solution_artifacts import checksum, load_phase5


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, data: object) -> None:
    with tempfile.NamedTemporaryFile(
        mode="w", dir=path.parent, encoding="utf-8", delete_on_close=False
    ) as file:
        json.dump(data, file, indent=2)
        file.write("\n")
        file.flush()
        Path(file.name).replace(path)


class FactoryServices:
    def __init__(
        self,
        manager: RepositoryManager,
        directory: Path,
        options: RunOptions,
        model: StructuredModel | None = None,
    ) -> None:
        self.manager = manager
        self.directory = directory
        self.options = options
        self._model = model
        self._indexes: dict[str, RepositoryIndex] = {}

    def model(self) -> StructuredModel:
        if self.options.reuse_only:
            raise ValueError("No-model artifact reuse cannot call a model")
        if self.options.model_budget == 0:
            raise RunStop("model_call_budget_exhausted")
        if self._model is None:
            try:
                model = load_model(self.manager.config)
                fingerprint = self.directory / "model-routing.json"
                if isinstance(model, ModelRouter):
                    expected = {"version": 1, "sha256": model.fingerprint()}
                    if fingerprint.exists():
                        if read_json(fingerprint) != expected:
                            raise ModelError(
                                "Model routing differs from the run configuration"
                            )
                    else:
                        write_json(fingerprint, expected)
                elif fingerprint.exists():
                    raise ModelError("Model routing cannot be disabled during resume")
                self._model = model
            except ModelError as error:
                raise RunStop("invalid_model_configuration") from error
        return self._model

    def initialize(self) -> tuple[str, str]:
        self.manager.prepare()
        pin = self.manager.require_baseline()
        baseline = read_json(self.manager.report)
        ids = read_json(self.manager.report.parent / "test_ids.json")["selected"]
        if not ids or len(set(ids)) != len(ids) or baseline.get("selected") != len(ids):
            raise ValueError("Pinned baseline test evidence is missing or inconsistent")
        if not self.options.reuse_only:
            harbor_version()
            _docker("info", "--format", "{{.ServerVersion}}")
        return pin.url, pin.base_commit

    def base_index(self, commit: str) -> RepositoryIndex:
        if "base" not in self._indexes:
            self._indexes["base"] = RepositoryIndex(self.manager.repo, commit)
        return self._indexes["base"]

    def analysis(self, commit: str) -> tuple[Path, bool]:
        path = (
            Path(self.options.analysis)
            if self.options.analysis
            else self.manager.workspace / "repository-analysis.json"
        )
        if path.is_file():
            try:
                data = TypeAdapter(RepositorySummary).validate_json(path.read_bytes())
            except ValueError:
                data = None
            if data is not None and data.base_commit == commit and data.files:
                return path, True
            if self.options.analysis:
                raise ValueError(
                    "Requested repository analysis does not match the pinned commit"
                )
        path = self.directory / "repository-analysis.json"
        write_json(path, asdict(self.base_index(commit).summary))
        return path, False

    def _upstream(self, expected: str) -> tuple[Path, UpstreamSnapshot]:
        path = self.directory / "upstream-repository"
        if not path.exists():
            command = ["git", "clone", "--no-checkout"]
            command += ["--depth=1"] if not expected else ["--filter=blob:none"]
            with tempfile.TemporaryDirectory(
                prefix="upstream-staging-", dir=self.directory
            ) as folder:
                pending = Path(folder) / "repository"
                subprocess.run(
                    [*command, "--", CLICK_URL, str(pending)],
                    check=True,
                    timeout=bounded_timeout(120),
                )
                pending.rename(path)
        revision = expected or git(path, "rev-parse", "HEAD")
        git(path, "cat-file", "-e", f"{revision}^{{commit}}")
        return path, UpstreamSnapshot(
            url=CLICK_URL, ref=git(path, "symbolic-ref", "HEAD"), revision=revision
        )

    def discover(
        self,
        commit: str,
        count: int,
        expected_upstream: str,
        previous: list[str],
        round_no: int,
        accepted_keys: set[str],
    ) -> Path:
        repo, snapshot = self._upstream(expected_upstream)
        meta = self.directory / "upstream-snapshot.json"
        if meta.is_file() and read_json(meta)["revision"] != snapshot.revision:
            raise ValueError("Run upstream snapshot cannot change")
        write_json(meta, snapshot.model_dump())
        directory = self.directory / f"proposal-pool-{round_no}"
        directory.mkdir(exist_ok=True)
        source = directory / "proposals.json"
        prior = []
        for existing in previous:
            prior.extend(self.read_pool(Path(existing), commit, snapshot.revision)[0])
        exclusions = self.exclusions(commit)
        identity = {
            "format": 1,
            "base_commit": commit,
            "upstream": snapshot.model_dump(),
            "count": count,
            "prior": [item.model_dump() for item in [*prior, *exclusions]],
        }
        metadata = directory / "pool.json"
        if metadata.exists() and read_json(metadata) != identity:
            raise ValueError(
                "Saved proposal pool belongs to different discovery inputs"
            )
        if not metadata.exists():
            write_json(directory / "upstream.json", snapshot.model_dump())
            write_json(metadata, identity)
        prefix = self._pool_prefix(directory, count)
        if len(prefix) < count:
            drafts = [item.model_dump() for item in prefix]

            def preserve(candidate: FeatureCandidate) -> None:
                drafts.append(candidate.model_dump())
                write_json(source, drafts)
                print(
                    f"Round {round_no}: generated {candidate.candidate_id}",
                    file=sys.stderr,
                )

            generate_candidates(
                self.base_index(commit),
                self.model(),
                count,
                prior=[*prior, *exclusions],
                local_focus=True,
                on_candidate=preserve,
                prefix=prefix,
            )
        return directory

    @staticmethod
    def _pool_prefix(directory: Path, count: int) -> list[FeatureCandidate]:
        path = directory / "proposals.json"
        if not path.is_file():
            return []
        prefix = TypeAdapter(list[FeatureCandidate]).validate_json(path.read_bytes())
        if len(prefix) > count or [p.candidate_id for p in prefix] != [
            f"candidate-{i:03d}" for i in range(1, len(prefix) + 1)
        ]:
            raise ValueError("Saved proposal prefix has inconsistent candidate IDs")
        return prefix

    def discovery_calls_required(self, round_no: int, count: int) -> int:
        directory = self.directory / f"proposal-pool-{round_no}"
        return count - len(self._pool_prefix(directory, count)) + 1

    def exclusions(self, commit: str) -> list[FeatureCandidate]:
        return [
            item.model_copy(
                update={
                    "candidate_id": "exclude-"
                    + self.candidate_ref(item, Path(existing))["key"]
                }
            )
            for existing in self.options.discovery_exclude
            for item in self.read_discovery(Path(existing), commit)[0]
        ]

    def read_pool(self, path: Path, commit: str, expected_upstream: str):
        if not (metadata := path / "pool.json").is_file():
            return self.read_discovery(path, commit, expected_upstream)
        identity = read_json(metadata)
        revision = identity["upstream"]["revision"]
        if (
            identity["format"] != 1
            or identity["base_commit"] != commit
            or read_json(path / "upstream.json") != identity["upstream"]
            or (expected_upstream and revision != expected_upstream)
        ):
            raise ValueError("Proposal pool pins disagree with run")
        proposals = self._pool_prefix(path, identity["count"])
        if len(proposals) != identity["count"]:
            raise ValueError("Proposal pool is incomplete")
        return proposals, []

    def review_path(self, pool: Path, candidate_id: str) -> Path:
        return self.directory / "candidate-reviews" / pool.name / candidate_id

    def review_pending(
        self,
        pool: Path,
        candidate_id: str,
        commit: str,
        revision: str,
        accepted_paths: list[tuple[str, str]],
        resolve_gaps: bool = False,
    ) -> Path:
        directory = self.review_path(pool, candidate_id)
        if (directory / "reviews.json").is_file():
            self.read_discovery(directory, commit, revision)
            return directory
        proposals, _ = self.read_pool(pool, commit, revision)
        candidate = next(
            item for item in proposals if item.candidate_id == candidate_id
        )
        repo, snapshot = self._upstream(revision)
        upstream = self._indexes.get("upstream")
        if upstream is None:
            upstream = self._indexes["upstream"] = RepositoryIndex(repo, revision)
        accepted = [
            load_accepted(Path(path), ident, commit)[0]
            for path, ident in accepted_paths
        ]
        directory.mkdir(parents=True, exist_ok=True)
        write_json(directory / "upstream.json", snapshot.model_dump())
        write_json(directory / "proposals.json", [candidate.model_dump()])
        initial = directory / "initial-review.json"
        decision = FeatureReviewer(
            self.base_index(commit), upstream, self.model()
        ).review(
            candidate,
            [*self.exclusions(commit), *accepted],
            resolve_gaps=resolve_gaps,
            first=ReviewDecision.model_validate_json(initial.read_bytes())
            if initial.is_file()
            else None,
            save_first=lambda review: write_json(initial, review.model_dump()),
        )
        write_json(directory / "reviews.json", [decision.model_dump()])
        return directory

    def read_discovery(self, path: Path, commit: str, expected_upstream: str = ""):
        snapshot = UpstreamSnapshot.model_validate_json(
            (path / "upstream.json").read_bytes()
        )
        if snapshot.url != CLICK_URL or not SHA.fullmatch(snapshot.revision):
            raise ValueError("Invalid upstream snapshot")
        if expected_upstream and expected_upstream != snapshot.revision:
            raise ValueError(
                "Discovery was reviewed against a different upstream revision"
            )
        model_proposals = TypeAdapter(list[FeatureCandidate])
        model_reviews = TypeAdapter(list[ReviewDecision])
        proposals = model_proposals.validate_json(
            (path / "proposals.json").read_bytes()
        )
        reviews = model_reviews.validate_json((path / "reviews.json").read_bytes())
        ids = [item.candidate_id for item in proposals]
        if len(ids) != len(set(ids)) or sorted(ids) != sorted(
            item.candidate_id for item in reviews
        ):
            raise ValueError("Discovery proposal and review IDs disagree")
        for review in reviews:
            if (
                review.base_audit.revision != commit
                or review.upstream_audit.revision != snapshot.revision
            ):
                raise ValueError("Discovery review revision disagrees with the run")
        return proposals, reviews

    @staticmethod
    def candidate_ref(item: FeatureCandidate, discovery: Path) -> CandidateRef:
        behavior = " ".join(re.findall(r"\w+", item.proposed_behavior.casefold()))
        return {
            "key": checksum(f"{discovery}:{item.candidate_id}".encode())[:20],
            "candidate_id": item.candidate_id,
            "discovery": str(discovery),
            "title": item.title,
            "domain": item.feature_domain,
            "fingerprint": checksum(behavior.encode()),
        }

    def phase5(self, current: CandidateRef, commit: str) -> Path:
        root = self._candidate_root(current, "phase5")
        if previous := self._finished(root, "baseline_report.json", current, commit):
            return previous
        source = self.options.phase5
        recovered = None
        if source and current["discovery"] == self.options.discovery:
            report = read_json(Path(source) / "baseline_report.json")
            if report.get("candidate_id") == current["candidate_id"] and (
                report.get("passed") is False
                or self.options.regenerate_tests
                or self.options.legacy_probe
            ):
                recovered = load_recovery(
                    Path(source),
                    Path(current["discovery"]),
                    current["candidate_id"],
                    current["key"],
                    commit,
                    regenerate_tests=self.options.regenerate_tests,
                    diagnose_tests=bool(self.options.legacy_probe),
                )
        return process_candidate(
            self.manager,
            Path(current["discovery"]),
            current["candidate_id"],
            self.model(),
            max_repairs=self.options.repairs,
            repository_index=self.base_index(commit),
            output_root=root,
            recovered=recovered,
            legacy_probe=Path(self.options.legacy_probe)
            if self.options.legacy_probe
            else None,
        )

    def diagnose(
        self, current: CandidateRef, phase5: Path, phase6: Path, commit: str
    ) -> Path | None:
        root = self._candidate_root(current, "phase5-recovery")
        if previous := self._finished(root, "baseline_report.json", current, commit):
            return previous
        original_ids = read_json(self.manager.report.parent / "test_ids.json")[
            "selected"
        ]
        inputs = load_phase5(phase5, commit, original_ids)
        report = read_json(phase6 / "solution_report.json")
        if report["phase5_checksums"] != inputs.checksums:
            raise ValueError("Diagnosis requires the exact tests used by Phase 6")
        failed = report["attempts"][-1]["verification"]["results"]["feature"][
            "failed_ids"
        ]
        names = {node.split("::")[-1].split("[")[0] for node in failed}
        if len(names) != 1 or not set(failed) <= set(inputs.feature_ids):
            return None
        test = names.pop()
        # Use the latest attempt that actually ran pytest, skipping cached failures.
        number = report["attempts"][-1].get(
            "reused_failed_verification_from", report["attempts"][-1]["number"]
        )
        outcomes = phase6 / f"attempt-{number}" / "feature" / "outcomes.json"
        if not outcomes.is_file():
            return None
        observed = read_json(outcomes)
        if not all(
            any(
                entry.get("phase") == "call"
                and entry.get("exception") == "AssertionError"
                for entry in observed.get(node, [])
            )
            for node in failed
        ):
            return None
        quality = TestQualityReview.model_validate(
            read_json(phase5 / "test_quality_review.json")["assessment"]
        )
        criteria = [
            entry.criterion_number for entry in quality.coverage if test in entry.tests
        ]
        if len(criteria) != 1:
            return None
        suite = GeneratedTests.model_validate(
            read_json(phase5 / "test_expectations.json")
            | {"python_code": inputs.tests.decode()}
        )
        requirements = read_requirements(inputs.instruction)
        candidate, _ = self.approved(current, commit)
        expectations = [
            item
            for item in suite.expectations
            if item.name == test
            and item.failure_type == "TypeError"
            and item.baseline == "fail"
        ]
        if len(expectations) != 1:
            return None
        probe = infer_legacy_probe(
            suite,
            test,
            criteria[0],
            requirements.public_api,
            requirements.current_behavior,
            [
                git(self.manager.repo, "show", f"{commit}:{path}")
                for path in candidate.source_files
            ],
            expectations[0].failure_message,
        )
        if probe is None:
            return None
        return process_candidate(
            self.manager,
            Path(current["discovery"]),
            current["candidate_id"],
            self.model(),
            max_repairs=1,
            repository_index=self.base_index(commit),
            output_root=root,
            recovered=BaselineRecovery(phase5, requirements, suite),
            legacy_probe=probe,
        )

    def phase6(self, current: CandidateRef, phase5: Path, commit: str) -> Path:
        root = self._candidate_root(current, "phase6")
        for report in sorted(root.glob("*/solution_report.json")):
            data = read_json(report)
            if (
                data.get("base_commit") == commit
                and data.get("candidate_id") == current["candidate_id"]
                and data.get("phase5_directory") == str(phase5.resolve())
            ):
                return report.parent
        return solve_candidate(
            self.manager,
            phase5,
            Path(current["discovery"]),
            self.model(),
            max_repairs=self.options.repairs,
            repository_index=self.base_index(commit),
            output_root=root,
        )

    def package(self, current: CandidateRef, phase5: Path, phase6: Path) -> Path:
        root = self._evidence_root(current, "tasks")
        path = root / f"click-{current['candidate_id']}"
        if path.exists():
            self.check_chain(path, phase5, phase6)
            return path
        return package_task(self.manager, phase5, phase6, root)

    def validate(self, current: CandidateRef, package: Path, retry: int) -> Path:
        root = self._evidence_root(current, f"validation-{retry}")
        for path in sorted(root.glob("*/validation_report.json")):
            report = read_json(path)
            if report.get("package") == str(
                package.resolve()
            ) and "interrupted" not in report.get("failures", []):
                return path
        timeout = min(self.options.harbor_timeout, self.options.stage_timeout / 2)
        result = (
            validate_task(self.manager, package, root, timeout=timeout, cleanup=True)
            / "validation_report.json"
        )
        if "interrupted" in read_json(result).get("failures", []):
            raise KeyboardInterrupt
        return result

    def check_chain(self, package: Path, phase5: Path, phase6: Path):
        evidence = inspect_package(package, self.manager)
        original_ids = read_json(self.manager.report.parent / "test_ids.json")[
            "selected"
        ]
        inputs = load_phase5(phase5, evidence.base_commit, original_ids)
        patch, _ = load_solution(phase6, inputs, phase5, evidence.base_commit)
        source = read_json(package.parent / f"{package.name}.packaging.json")
        if (
            source["phase5_checksums"] != inputs.checksums
            or Path(source["phase5_directory"]).resolve() != phase5.resolve()
            or Path(source["phase6_directory"]).resolve() != phase6.resolve()
            or checksum(patch) != evidence.patch_digest
            or evidence.candidate_id != inputs.candidate_id
        ):
            raise ValueError("Phase 5, Phase 6 and package provenance do not agree")
        return evidence

    def acceptance(
        self, package: Path, phase5: Path, phase6: Path, validation: Path
    ) -> dict:
        evidence = self.check_chain(package, phase5, phase6)
        report = ValidationReport.model_validate_json(validation.read_bytes())
        if (
            not report.accepted
            or report.failures
            or report.package_checksum != evidence.digest
            or Path(report.package).resolve() != package.resolve()
            or report.base_commit != evidence.base_commit
            or report.candidate_id != evidence.candidate_id
            or report.task_id != evidence.task_id
            or report.harbor_version is None
            or not report.harbor_version.startswith("0.25.")
        ):
            raise ValueError("Saved Harbor report did not accept this package")
        rewards = {}
        counts = {}
        ids = set()
        for agent, trial in (("nop", report.nop), ("oracle", report.oracle)):
            if trial is None or not trial.accepted or not trial.trial_directory:
                raise ValueError("Saved Harbor report has incomplete trial evidence")
            artifacts = Path(trial.artifact_directory).resolve()
            if artifacts != validation.parent.resolve() / agent:
                raise ValueError("Trial evidence is outside the recorded validation")
            trial_file = Path(trial.trial_directory) / "result.json"
            start = datetime.fromisoformat(
                read_json(trial_file)["started_at"]
            ).timestamp()
            actual = parse_trial(
                agent,
                artifacts,
                Execution(trial.exit_code, trial.elapsed_seconds, start),
                package.resolve(),
                evidence,
            )
            if (
                not actual.accepted
                or actual.trial_id in ids
                or actual.trial_id != trial.trial_id
            ):
                raise ValueError(
                    "Raw Harbor evidence does not verify the saved acceptance"
                )
            ids.add(actual.trial_id)
            rewards[agent] = actual.reward
            counts[agent] = actual.counts
        return {
            "rewards": rewards,
            "counts": counts,
            "package_checksum": evidence.digest,
        }

    def _evidence_root(self, current: CandidateRef, stage: str) -> Path:
        if not (self.directory / ".artifact-layout-v2").is_file():
            return self._candidate_root(current, stage)
        prefix = ("outputs", "tasks") if stage == "tasks" else ("reports", "local")
        root = self.manager.root
        for part in (*prefix, "runs", self.directory.name, current["key"], stage):
            if Path(part).name != part or part in {"", ".", ".."}:
                raise ValueError("Invalid run artifact path component")
            root /= part
            if root.is_symlink():
                raise ValueError("Run artifact paths cannot be symlinks")
        root.mkdir(parents=True, exist_ok=True)
        return root

    def _candidate_root(self, current: CandidateRef, stage: str) -> Path:
        root = self.directory / "candidates" / current["key"] / stage
        root.mkdir(parents=True, exist_ok=True)
        return root

    @staticmethod
    def _finished(
        root: Path, filename: str, candidate: CandidateRef, commit: str
    ) -> Path | None:
        for path in sorted(root.glob(f"*/{filename}")):
            data = read_json(path)
            if (
                data.get("base_commit") == commit
                and data.get("candidate_id") == candidate["candidate_id"]
            ):
                return path.parent
        return None

    @staticmethod
    def approved(current: CandidateRef, commit: str):
        return load_accepted(
            Path(current["discovery"]), current["candidate_id"], commit
        )
