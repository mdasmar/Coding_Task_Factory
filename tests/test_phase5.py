import json
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from test_feature_review import assessment, draft

from task_factory.feature_tests import GeneratedTests, inspect_tests
from task_factory.llm import ChatModel, FakeModel, ModelSettings, StructuredOutputError
from task_factory.phase5 import process_candidate
from task_factory.phase5_baseline import (
    DockerBaselineRunner,
    SuiteRun,
    classify_baseline,
)
from task_factory.repository import CLICK_URL, RepositoryManager, git, verify_clean
from task_factory.requirements_writer import load_accepted

FEATURE_ID = "tests/_task_factory_feature/test_feature.py::test_feature"
COMPAT_ID = "tests/_task_factory_feature/test_feature.py::test_legacy"
REGRESSION_ID = "tests/test_core.py::test_original"
CODE = """import click

def test_feature():
    assert click.Command("a").name == "b", "feature output differs"

def test_legacy():
    assert click.Command("a").name == "a"
"""
EXPECTED = [
    {
        "name": "test_feature",
        "baseline": "fail",
        "failure_type": "AssertionError",
        "failure_message": "feature output differs",
    },
    {
        "name": "test_legacy",
        "baseline": "pass",
        "failure_type": "none",
        "failure_message": "none",
    },
]
REQUIREMENTS = dict.fromkeys(
    (
        "title",
        "objective",
        "current_behavior",
        "required_behavior",
        "public_api",
        "defaults",
        "backward_compatibility",
        "edge_cases_and_errors",
    ),
    "Fixture behavior",
) | {
    "acceptance_criteria": ["Exercise the behavior", "Keep legacy behavior"],
    "examples": [],
}
QUALITY = dict.fromkeys(
    (
        "meaningful_assertions",
        "deterministic",
        "in_scope",
        "observable_behavior",
        "regression_tests_untouched",
        "self_contained",
        "expected_failures_justified",
    ),
    True,
) | {
    "coverage": [
        {"criterion_number": 1, "tests": ["test_feature"]},
        {"criterion_number": 2, "tests": ["test_legacy"]},
    ],
    "findings": [],
}


def _json(path: Path, data: object) -> None:
    path.write_text(json.dumps(data))


@pytest.fixture
def saved(tmp_path: Path) -> tuple[RepositoryManager, Path]:
    manager = RepositoryManager(tmp_path)
    repo = manager.repo
    for file, text in {
        "src/click/core.py": "def report_mode():\n    return 'brief'\n",
        "tests/test_core.py": "def test_original():\n    assert True\n",
        "docs/output.md": "The current report is brief.\n",
        "LICENSE.txt": "source and binary forms\nNeither the name\nAS IS\n",
    }.items():
        target = repo / file
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)
    git(repo, "init", "-q")
    git(repo, "remote", "add", "origin", CLICK_URL)
    git(repo, "config", "user.name", "Fixture")
    git(repo, "config", "user.email", "fixture@example.invalid")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "base")
    git(repo, "tag", "1.0.0")
    git(repo, "switch", "--detach")
    pin = manager.prepare()
    output = manager.workspace / "feature-review-fixture"
    output.mkdir(parents=True)
    manager.report.parent.mkdir()
    _json(manager.report, {"base_commit": pin.base_commit, "passed": True})
    _json(manager.report.parent / "test_ids.json", {"selected": [REGRESSION_ID]})
    _json(output / "proposals.json", [{**draft(), "candidate_id": "candidate-001"}])
    audit = {
        "revision": pin.base_commit,
        "terms": ["report_mode"],
        "searched_files": {},
        "excerpted_files": ["src/click/core.py"],
    }
    _json(
        output / "reviews.json",
        [
            {
                "candidate_id": "candidate-001",
                "accepted": True,
                "rejection_reasons": [],
                "assessment": json.loads(assessment()),
                "base_audit": audit,
                "upstream_audit": audit,
                "uncertainty": "Fixture",
                "evidence": [
                    {
                        "evidence_id": tag,
                        "revision": pin.base_commit,
                        "area": "source",
                        "path": "src/click/core.py",
                        "start": 1,
                        "end": 2,
                        "text": "def report_mode():\n    return 'brief'",
                    }
                    for tag in ("base-1", "upstream-1")
                ],
            }
        ],
    )
    _json(output / "upstream.json", {"revision": pin.base_commit})
    return manager, output


def _suite(code=CODE):
    return GeneratedTests.model_validate(
        {"python_code": code, "expectations": EXPECTED}
    )


def _runs() -> dict[str, SuiteRun]:
    good = [
        {"phase": phase, "outcome": "passed", "xfail": False}
        for phase in ("setup", "call", "teardown")
    ]
    bad = [*good]
    bad[1] = {
        **good[1],
        "outcome": "failed",
        "exception": "AssertionError",
        "message": "feature output differs",
    }
    ids = [FEATURE_ID, COMPAT_ID]
    names = {FEATURE_ID: "test_feature", COMPAT_ID: "test_legacy"}
    return {
        "collection": SuiteRun(0, ids, names, {}),
        "feature": SuiteRun(1, ids, names, {FEATURE_ID: bad, COMPAT_ID: good}),
        "regression": SuiteRun(0, [REGRESSION_ID], {}, {REGRESSION_ID: good}),
    }


class MockDocker:
    def run(self, worktree, base_commit, test_file, output):
        verify_clean(worktree, base_commit)
        assert test_file.read_text() == CODE
        for name in ("collection", "feature", "regression"):
            (output / f"{name}.log").write_text("mock execution fixture")
        return _runs()


def test_load_approved_and_reject_unapproved(saved) -> None:
    manager, previous = saved
    commit = manager.read_pin().base_commit
    candidate, review = load_accepted(previous, "candidate-001", commit)
    assert review.accepted and candidate.title.startswith("Fixture")
    rejected = review.model_copy(update={"accepted": False})
    _json(previous / "reviews.json", [rejected.model_dump()])
    with pytest.raises(ValueError, match="accepted novelty review"):
        load_accepted(previous, "candidate-001", commit)


def test_mocked_phase5_workflow(saved) -> None:
    manager, previous = saved
    prior = {path.name: path.read_bytes() for path in previous.iterdir()}
    model = FakeModel(map(json.dumps, [REQUIREMENTS, _suite().model_dump(), QUALITY]))
    result = process_candidate(manager, previous, "candidate-001", model, MockDocker())
    assert json.loads((result / "baseline_report.json").read_text())["passed"]
    assert json.loads((result / "test_quality_review.json").read_text())["approved"]
    assert json.loads((result / "fail_to_pass.json").read_text()) == [FEATURE_ID]
    assert json.loads((result / "pass_to_pass.json").read_text()) == [REGRESSION_ID]
    assert json.loads((result / "backward_compatibility.json").read_text()) == [
        COMPAT_ID
    ]
    assert "## Acceptance criteria" in (result / "instruction.md").read_text()
    assert (result / "tests/test_feature.py").read_text() == CODE
    assert all((result / f"{name}.log").is_file() for name in _runs())
    assert len(git(manager.repo, "worktree", "list").splitlines()) == 1
    assert prior == {path.name: path.read_bytes() for path in previous.iterdir()}
    assert "acceptance_criteria: 1–16 items" in model.prompts[0]
    assert "python_code: at least 1 character" in model.prompts[1]
    assert "findings: 0–32 items" in model.prompts[2]


def test_quality_review_rejects_uncovered_requirements(saved) -> None:
    manager, previous = saved
    quality = {**QUALITY, "coverage": QUALITY["coverage"][:1]}
    model = FakeModel(map(json.dumps, [REQUIREMENTS, _suite().model_dump(), quality]))
    output = process_candidate(manager, previous, "candidate-001", model, MockDocker())
    assert not (output / "fail_to_pass.json").exists()
    review = json.loads((output / "test_quality_review.json").read_text())
    assert not review["approved"]
    assert any("every acceptance criterion" in reason for reason in review["reasons"])


def test_rejects_invalid_python_and_empty_code() -> None:
    with pytest.raises(ValueError, match="not valid Python"):
        inspect_tests(_suite("def test_feature("))
    with pytest.raises(StructuredOutputError):
        FakeModel([json.dumps({"python_code": "", "expectations": EXPECTED})]).complete(
            "generate", GeneratedTests
        )


@pytest.mark.parametrize("changed", ["collection", "unexpected_feature", "regression"])
def test_baseline_rejects_unexpected_runs(changed: str) -> None:
    runs = _runs()
    if changed == "collection":
        runs["collection"] = SuiteRun(2, [], {}, {})
    elif changed == "unexpected_feature":
        runs["feature"].outcomes[FEATURE_ID][1]["exception"] = "ImportError"
    else:
        runs["regression"] = SuiteRun(1, [REGRESSION_ID], {}, {})
    result = classify_baseline(runs, _suite(), [REGRESSION_ID])
    assert not result["passed"]
    assert result["pass_to_pass"] == []


def test_docker_collection_reads_actual_node_ids(tmp_path, monkeypatch) -> None:
    def subprocess_run(command, **kwargs):
        assert "--network=none" in command
        assert "--read-only" in command
        assert "--collect-only" in command
        match = next(arg for arg in command if arg.endswith(",dst=/evidence"))
        evidence = Path(match.split("src=")[1].split(",dst=")[0])
        _json(
            evidence / "test_ids.json",
            {"selected": [FEATURE_ID], "names": {FEATURE_ID: "test_feature"}},
        )
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr("task_factory.phase5_baseline.subprocess.run", subprocess_run)
    result = DockerBaselineRunner()._run_suite(
        "fixture-image",
        tmp_path,
        tmp_path / "test_feature.py",
        tmp_path,
        "collection",
        ["--collect-only"],
    )
    assert result.selected == [FEATURE_ID]
    assert result.names == {FEATURE_ID: "test_feature"}


def _with_feature_body(body: str, prefix: str = "") -> GeneratedTests:
    return _suite(
        prefix
        + CODE.replace(
            'assert click.Command("a").name == "b", "feature output differs"', body
        )
    )


@pytest.mark.parametrize(
    "body",
    [
        "click.Command('a')",
        "assert True",
        "assert 1 == 1",
        "pytest.raises(ValueError)",
    ],
)
def test_static_checks_reject_placeholder_assertions(body: str) -> None:
    with pytest.raises(ValueError, match="test_feature needs a nontrivial assertion"):
        inspect_tests(_with_feature_body(body, "import pytest\n"))


@pytest.mark.parametrize(
    ("prefix", "body"),
    [
        ("", "assert click.Command('a').name == 'b'"),
        ("import pytest\n", "with pytest.raises(ValueError):\n        int('bad')"),
        (
            "from pytest import raises as raises_error\n",
            "with raises_error(ValueError):\n        int('bad')",
        ),
        ("import pytest as pt\n", "pt.raises(ValueError, int, 'bad')"),
    ],
)
def test_static_checks_accept_behavioral_assertion_mechanisms(
    prefix: str, body: str
) -> None:
    inspect_tests(_with_feature_body(body, prefix))


def test_mocked_workflow_repairs_weak_test_without_rewriting_requirements(
    saved,
) -> None:
    manager, previous = saved
    weak = _with_feature_body("assert True")
    model = FakeModel(
        map(
            json.dumps,
            [
                REQUIREMENTS,
                weak.model_dump(),
                _suite().model_dump(),
                QUALITY,
            ],
        )
    )
    output = process_candidate(manager, previous, "candidate-001", model, MockDocker())
    report = json.loads((output / "baseline_report.json").read_text())
    quality = json.loads((output / "test_quality_review.json").read_text())
    assert report["passed"] and quality["approved"]
    assert [item["approved"] for item in quality["attempts"]] == [False, True]
    assert "test_feature needs a nontrivial assertion" in model.prompts[2]
    assert "Keep test names and unrelated behavior" in model.prompts[2]
    assert "Exclude placeholders" in model.prompts[1]
    assert "Turn examples into behavioral input/output checks" in model.prompts[1]
    assert "acceptance_criteria: 1–16 items" in model.prompts[0]
    assert len(model.prompts) == 4
    assert quality["assessment"]["coverage"] == QUALITY["coverage"]
    assert (output / "tests/attempt-1/test_feature.py").read_text() == weak.python_code
    assert (output / "tests/attempt-2/test_feature.py").read_text() == CODE
    assert (output / "instruction.md").read_text().count("## Acceptance criteria") == 1


def test_quality_budget_exhaustion_retains_failure_and_suites(saved) -> None:
    manager, previous = saved
    weak = _with_feature_body("assert True").model_dump()
    attempts = [
        weak | {"python_code": weak["python_code"] + f"\n# Attempt {number}\n"}
        for number in range(3)
    ]
    model = FakeModel(map(json.dumps, [REQUIREMENTS, *attempts]))
    output = process_candidate(manager, previous, "candidate-001", model, MockDocker())
    report = json.loads((output / "baseline_report.json").read_text())
    quality = json.loads((output / "test_quality_review.json").read_text())
    assert report["stage"] == "test quality"
    assert "test_feature needs a nontrivial assertion" in report["error"]
    assert len(quality["attempts"]) == 3
    assert len(model.prompts) == 4
    assert not (output / "fail_to_pass.json").exists()
    assert all(
        (output / f"tests/attempt-{n}/test_feature.py").is_file() for n in (1, 2, 3)
    )


def test_unchanged_regeneration_stops_without_another_model_call(saved):
    manager, previous = saved
    weak = _with_feature_body("assert True").model_dump()
    model = FakeModel(map(json.dumps, [REQUIREMENTS, weak, weak]))
    output = process_candidate(manager, previous, "candidate-001", model, MockDocker())
    report = json.loads((output / "baseline_report.json").read_text())
    assert "without repair progress" in report["error"]
    assert len(model.prompts) == 3


def test_repair_rejects_unrelated_changes_and_preserves_original_reference(
    saved,
) -> None:
    manager, previous = saved
    weak = _with_feature_body("assert True")
    collateral = _suite(
        CODE.replace('Command("a").name == "a"', 'Command("z").name == "z"')
    )
    model = FakeModel(
        map(
            json.dumps,
            [
                REQUIREMENTS,
                weak.model_dump(),
                collateral.model_dump(),
                _suite().model_dump(),
                QUALITY,
            ],
        )
    )
    output = process_candidate(manager, previous, "candidate-001", model, MockDocker())
    quality = json.loads((output / "test_quality_review.json").read_text())
    assert quality["approved"]
    assert (
        "test_legacy was changed outside the targeted correction"
        in quality["attempts"][1]["reasons"]
    )
    feedback = json.loads(model.prompts[3].split("\n")[-1])["repair"]
    assert feedback["suite"]["python_code"] == weak.python_code
    assert feedback["target_tests"] == ["test_feature"]


def test_one_configured_attempt_disables_quality_repairs(saved) -> None:
    manager, previous = saved
    responses = iter([REQUIREMENTS, _with_feature_body("assert True").model_dump()])
    count = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal count
        count += 1
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {"content": json.dumps(next(responses))},
                    }
                ]
            },
        )

    settings = ModelSettings.load(
        environ={
            "TASK_FACTORY_LLM_MODEL": "fixture",
            "TASK_FACTORY_LLM_API_KEY": "placeholder",
            "TASK_FACTORY_LLM_MAX_ATTEMPTS": "1",
        }
    )
    model = ChatModel(settings, transport=httpx.MockTransport(handler))
    output = process_candidate(manager, previous, "candidate-001", model, MockDocker())
    report = json.loads((output / "baseline_report.json").read_text())
    assert count == 2
    assert not report["passed"]
    assert "test_feature needs a nontrivial assertion" in report["error"]


def test_repair_does_not_resend_original_context(monkeypatch, saved) -> None:
    manager, previous = saved
    monkeypatch.setattr(
        "task_factory.phase5.original_context", lambda *_: [{"source": "z" * 22_000}]
    )
    invalid = _suite("import gzip\n" + CODE)
    invalid_syntax = _suite(CODE + "\x00")
    model = FakeModel(
        map(
            json.dumps,
            [
                REQUIREMENTS,
                invalid.model_dump(),
                invalid_syntax.model_dump(),
                _suite().model_dump(),
                QUALITY,
            ],
        )
    )
    output = process_candidate(manager, previous, "candidate-001", model, MockDocker())
    assert json.loads((output / "baseline_report.json").read_text())["passed"]
    assert "z" * 22_000 in model.prompts[1]
    for prompt in model.prompts[2:4]:
        payload = json.loads(prompt.splitlines()[-1])
        assert "context" not in payload
        assert "Acceptance criteria" in payload["requirements"]
        assert "Allowed import roots:" in prompt
        assert '"python_code":' in prompt
    assert "line 1: gzip" in model.prompts[2]
    assert "literal NUL byte" in model.prompts[3]


def test_quality_repair_budget_stop_preserves_partial_evidence(saved) -> None:
    from task_factory.execution_budget import RunStop

    manager, previous = saved

    class Exhausted(FakeModel):
        def complete(self, prompt, schema):
            if len(self.prompts) == 2:
                raise RunStop("model_call_budget_exhausted")
            return super().complete(prompt, schema)

    invalid = _suite("import gzip\n" + CODE)
    model = Exhausted(map(json.dumps, [REQUIREMENTS, invalid.model_dump()]))
    with pytest.raises(RunStop, match="model_call_budget_exhausted"):
        process_candidate(manager, previous, "candidate-001", model, MockDocker())
    output = next(manager.workspace.glob("phase5-candidate-001-*"))
    report = json.loads((output / "baseline_report.json").read_text())
    review = json.loads((output / "test_quality_review.json").read_text())
    assert report["stage"] == "test quality"
    assert report["error"] == "model_call_budget_exhausted"
    assert review["attempts"][0]["repair_error"] == report["error"]
    assert (
        output / "tests/attempt-1/test_feature.py"
    ).read_text() == invalid.python_code
    assert (output / "instruction.md").is_file()


def _metadata_case():
    requirements = {
        **REQUIREMENTS,
        "acceptance_criteria": ["Exercise the new behavior"],
        "backward_compatibility": "An existing command retains its configured name.",
    }
    review = {**QUALITY, "coverage": QUALITY["coverage"][:1]}
    compatibility = {
        "test": "test_legacy",
        "requirement_quote": requirements["backward_compatibility"],
        "assertion": 'assert click.Command("a").name == "a"',
    }
    return requirements, review, compatibility


def test_coverage_only_repair_preserves_source_and_expectations(saved):
    manager, previous = saved
    requirements, review, compatibility = _metadata_case()
    mapping = {
        "coverage": review["coverage"],
        "compatibility_coverage": [compatibility],
    }
    suite = _suite()
    model = FakeModel(
        map(json.dumps, [requirements, suite.model_dump(), review, mapping])
    )
    output = process_candidate(manager, previous, "candidate-001", model, MockDocker())
    quality = json.loads((output / "test_quality_review.json").read_text())
    assert quality["approved"]
    assert quality["repair_mode"] == "coverage_metadata"
    assert quality["original_coverage_errors"] == [
        "Coverage must reference all and only declared test functions. Unmapped: ['test_legacy']. Unknown: []."
    ]
    assert quality["assessment"]["compatibility_coverage"] == [compatibility]
    assert len(quality["attempts"]) == 1
    assert (output / "tests/test_feature.py").read_text() == suite.python_code
    assert json.loads(
        (output / "test_expectations.json").read_text()
    ) == suite.model_dump(exclude={"python_code"})
    assert "Correct only test coverage metadata" in model.prompts[-1]
    assert (output / "fail_to_pass.json").exists()


@pytest.mark.parametrize(
    "problem",
    [
        "invented_criterion",
        "arbitrary_numbered",
        "made_up_requirement",
        "wrong_assertion",
        "wrong_approved_api",
        "baseline_failure",
        "unknown_test",
    ],
)
def test_invalid_metadata_repair_stops_without_code_repair(saved, problem):
    manager, previous = saved
    requirements, review, entry = _metadata_case()
    coverage = review["coverage"]
    if problem == "invented_criterion":
        coverage = [*coverage, {"criterion_number": 2, "tests": ["test_legacy"]}]
    elif problem == "arbitrary_numbered":
        coverage = [{"criterion_number": 1, "tests": ["test_feature", "test_legacy"]}]
    elif problem == "made_up_requirement":
        entry["requirement_quote"] = "It must invent new command behavior."
    elif problem == "wrong_approved_api":
        requirements["backward_compatibility"] += (
            " Existing legacy_hook behavior is preserved."
        )
        entry["requirement_quote"] = "Existing legacy_hook behavior is preserved."
    elif problem == "wrong_assertion":
        entry["assertion"] = "assert something_else()"
    elif problem == "baseline_failure":
        entry["test"] = "test_feature"
    elif problem == "unknown_test":
        entry["test"] = "test_not_declared"
    mapping = {"coverage": coverage, "compatibility_coverage": [entry]}
    model = FakeModel(
        map(json.dumps, [requirements, _suite().model_dump(), review, mapping])
    )
    output = process_candidate(manager, previous, "candidate-001", model, MockDocker())
    quality = json.loads((output / "test_quality_review.json").read_text())
    assert not quality["approved"]
    assert len(quality["attempts"]) == 1
    assert len(model.prompts) == 4
    assert (output / "tests/test_feature.py").read_text() == CODE
    assert not (output / "fail_to_pass.json").exists()


def test_standalone_cli_runner_cannot_expose_click_exception():
    from task_factory.feature_tests import review_tests
    from task_factory.requirements_writer import FeatureRequirements

    source = CODE.replace(
        '    assert click.Command("a").name == "b", "feature output differs"',
        "    runner = CliRunner()\n"
        "    result = runner.invoke(command, [])\n"
        "    assert isinstance(result.exception, click.ClickException)",
    )
    source = "from click.testing import CliRunner\n" + source
    requirements = FeatureRequirements.model_validate(REQUIREMENTS)
    report, reasons = review_tests(
        FakeModel([json.dumps(QUALITY)]), requirements, _suite(source)
    )
    assert report.defects[0].test == "test_feature"
    assert report.defects[0].criterion_number == 1
    assert "converted into SystemExit" in reasons[0]
    non_standalone = source.replace(
        "invoke(command, [])", "invoke(command, [], standalone_mode=False)"
    )
    _, reasons = review_tests(
        FakeModel([json.dumps(QUALITY)]), requirements, _suite(non_standalone)
    )
    assert not reasons


def test_compatibility_check_can_verify_default_by_omitting_new_flag():
    import ast

    from task_factory.feature_tests import _references_quoted_api

    test = ast.parse(
        "def test_default():\n    assert wrap_text('input') == 'input'\n"
    ).body[0]
    quote = "The preserve_newlines defaults to False. Callers that do not opt in retain the previous output."
    assert _references_quoted_api(
        test,
        quote,
        [
            "Call wrap_text(...) without passing preserve_newlines; the result is unchanged."
        ],
    )
    assert not _references_quoted_api(
        test,
        quote,
        [
            "Call unrelated(...) without passing preserve_newlines; the result is unchanged."
        ],
    )
    assert _references_quoted_api(
        test,
        "Callers that do not pass break_long_words retain prior output.",
        ["Call src/example.py:wrap_text while omitting break_long_words."],
    )
    assert not _references_quoted_api(
        test,
        "Callers that do not pass break_long_words retain prior output.",
        ["Call src/example.py:unrelated while omitting break_long_words."],
    )


def test_requires_a_baseline_pass_compatibility_test():
    source = CODE[: CODE.index("def test_legacy")]
    suite = _suite(source).model_copy(
        update={"expectations": _suite().expectations[:1]}
    )
    with pytest.raises(
        ValueError, match="no baseline-pass backward compatibility test"
    ):
        inspect_tests(suite)


def test_reused_failed_assessment_drives_repair_but_requires_fresh_review(tmp_path):
    from task_factory.feature_tests import TestQualityReview
    from task_factory.phase5 import _validate_and_repair
    from task_factory.requirements_writer import FeatureRequirements

    prior = TestQualityReview.model_validate(
        {
            **QUALITY,
            "deterministic": False,
            "defects": [
                {
                    "test": "test_feature",
                    "category": "assertion",
                    "criterion_number": 1,
                    "evidence": "The saved check does not distinguish the new output.",
                    "correction": "Verify the entire new output.",
                }
            ],
        }
    )
    expected = CODE.replace(
        'assert click.Command("a").name == "b", "feature output differs"',
        'result = click.Command("a").name\n    assert result == "b", "feature output differs"',
    )
    new_function = expected[
        expected.index("def test_feature") : expected.index("def test_legacy")
    ].strip()
    model = FakeModel(
        map(
            json.dumps,
            [
                {
                    "edits": [
                        {
                            "target_file": "tests/test_feature.py",
                            "target": "test_feature",
                            "operation": "replace_test",
                            "replacement": new_function,
                            "criterion_number": 1,
                            "reason": "Check the full observable output.",
                        }
                    ]
                },
                QUALITY,
            ],
        )
    )
    suite, path = _validate_and_repair(
        model,
        FeatureRequirements.model_validate(REQUIREMENTS),
        [],
        _suite(),
        tmp_path,
        2,
        prior_review=prior,
    )
    report = json.loads((tmp_path / "test_quality_review.json").read_text())
    assert report["attempts"][0]["reused_repair_assessment"]
    assert not report["attempts"][0]["approved"]
    assert report["approved"]
    assert len(model.prompts) == 2
    assert "Review these tests independently" in model.prompts[1]
    assert new_function in path.read_text() == suite.python_code


def test_compatibility_assertion_evidence_ignores_only_formatting():
    import ast

    from task_factory.feature_tests import _cites_behavioral_assertion

    definition = ast.parse(
        "def test_legacy():\n    assert result is None, \\\n        'expected empty state'\n"
    ).body[0]
    assert _cites_behavioral_assertion(
        definition, 'assert result is None, "expected empty state"'
    )
    assert not _cites_behavioral_assertion(
        definition, 'assert result is not None, "expected empty state"'
    )


@pytest.mark.parametrize("expression", ["sys.getfilesystemencoding()", "sys.modules"])
def test_sys_allowance_is_limited_to_filesystem_encoding(expression):
    source = "import sys\n" + CODE.replace(
        '    assert click.Command("a").name == "b", "feature output differs"',
        f"    assert {expression} == 'example'",
    )
    if expression.endswith("()"):
        inspect_tests(_suite(source))
    else:
        with pytest.raises(ValueError, match="only read the filesystem encoding"):
            inspect_tests(_suite(source))


def test_quality_budget_reformats_ast_without_changing_suite():
    import ast

    from task_factory.feature_tests import review_tests
    from task_factory.requirements_writer import FeatureRequirements

    source = "# " + "comment " * 3500 + "\n" + CODE
    suite = _suite(source)

    def handler(request):
        messages = json.loads(request.content)["messages"]
        payload = json.loads(messages[-1]["content"].splitlines()[-1])
        assert ast.dump(ast.parse(payload["tests"]["python_code"])) == ast.dump(
            ast.parse(source)
        )
        assert "comment " * 10 not in messages[-1]["content"]
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {"content": json.dumps(QUALITY)},
                    }
                ]
            },
        )

    model = ChatModel(
        ModelSettings(provider="openai", model="fixture", api_key="fixture"),
        transport=httpx.MockTransport(handler),
    )
    _, reasons = review_tests(
        model, FeatureRequirements.model_validate(REQUIREMENTS), suite
    )
    assert reasons == []
    assert suite.python_code == source
