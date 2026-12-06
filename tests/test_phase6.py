import json
from dataclasses import replace
from types import SimpleNamespace

import pytest
from test_phase5 import (
    COMPAT_ID,
    FEATURE_ID,
    QUALITY,
    REGRESSION_ID,
    REQUIREMENTS,
    MockDocker,
    _runs,
    _suite,
)
from test_phase5 import saved as saved

from task_factory.analysis import SearchHit
from task_factory.llm import FakeModel
from task_factory.phase5 import process_candidate
from task_factory.phase6 import _source_context, solve_candidate
from task_factory.repository import check_patch, git, verify_clean
from task_factory.solution_artifacts import checksum, load_phase5
from task_factory.solution_edits import (
    PatchError,
    SolutionEdits,
    SourceSyntaxError,
    apply_edits,
)
from task_factory.solution_verification import verify_results

SOURCE = "src/click/core.py"


def test_solution_source_context_includes_body_after_long_docstring():
    lines = [
        "def render(text):",
        '    """Existing rendering options.',
        *["    More documentation."] * 24,
        '    """',
        "    return helper(text, normalize=False)",
    ]
    symbol = SimpleNamespace(
        name="render",
        qualified_name="render",
        docstring="Existing rendering options.",
        kind="function",
        start=1,
        end=len(lines),
    )
    file = SimpleNamespace(
        path=SOURCE, area="source", line_count=len(lines), symbols=(symbol,)
    )
    index = SimpleNamespace(
        summary=SimpleNamespace(files=(file,)),
        read=lambda path, start, end: SearchHit(
            path, start, end, "\n".join(lines[start - 1 : end])
        ),
    )
    excerpts = _source_context(index, {SOURCE}, "Add an option to render.")
    assert excerpts[-1]["start"] == len(lines)
    assert excerpts[-1]["text"] == "    return helper(text, normalize=False)"


@pytest.fixture
def approved(saved):
    manager, discovery = saved
    output = process_candidate(
        manager,
        discovery,
        "candidate-001",
        FakeModel(map(json.dumps, [REQUIREMENTS, _suite().model_dump(), QUALITY])),
        MockDocker(),
    )
    for name, suite in _runs().items():
        directory = output / name
        directory.mkdir()
        (directory / "test_ids.json").write_text(
            json.dumps(
                {
                    "selected": suite.selected,
                    "names": suite.names,
                }
            )
        )
        (directory / "outcomes.json").write_text(json.dumps(suite.outcomes))
    return manager, discovery, output


def _edit(old="return 'brief'", new="return 'detailed'"):
    return {"edits": [{"path": SOURCE, "old": old, "new": new}]}


def _passing():
    runs = _runs()
    feature = runs["feature"]
    feature.outcomes[FEATURE_ID] = feature.outcomes[COMPAT_ID]
    runs["feature"] = replace(feature, exit_code=0)
    return runs


class MockSolutionRunner:
    def __init__(self, succeeds=True):
        self.worktrees = []
        self.succeeds = succeeds

    def run_solution(self, worktree, commit, test_file, output):
        assert git(worktree, "rev-parse", "HEAD") == commit
        assert test_file.read_text() == _suite().python_code
        self.worktrees.append(worktree)
        for name in ("collection", "feature", "regression"):
            (output / f"{name}.log").write_text("mock execution")
        if self.succeeds and "return 'detailed'" in (worktree / SOURCE).read_text():
            return _passing()
        return _runs()


def test_load_successful_artifacts_and_reject_wrong_base(approved):
    manager, _, phase5 = approved
    inputs = load_phase5(phase5, manager.read_pin().base_commit, [REGRESSION_ID])
    assert inputs.feature_ids == [FEATURE_ID] and inputs.compatibility_ids == [
        COMPAT_ID
    ]
    assert inputs.checksums["tests/test_feature.py"] == checksum(inputs.tests)
    with pytest.raises(ValueError, match="does not match"):
        load_phase5(phase5, "0" * 40, [REGRESSION_ID])


@pytest.mark.parametrize("mode", ["failed", "missing", "inconsistent"])
def test_reject_invalid_phase5_artifacts(approved, mode):
    manager, _, phase5 = approved
    report = phase5 / "baseline_report.json"
    if mode == "failed":
        report.write_text('{"passed": false}')
    elif mode == "missing":
        (phase5 / "regression.log").unlink()
    else:
        (phase5 / "fail_to_pass.json").write_text('["unverified"]')
    with pytest.raises(ValueError):
        load_phase5(phase5, manager.read_pin().base_commit, [REGRESSION_ID])


@pytest.mark.parametrize(
    "path",
    [
        "/tmp/elsewhere.py",
        "src/click/../../tests/test_core.py",
        "tests/test_core.py",
        "src/click/secret.dat",
    ],
)
def test_unsafe_edits_are_rejected(saved, path):
    manager, _ = saved
    path_checkout = manager.create_candidate("unsafe")
    commit = manager.read_pin().base_commit
    proposal = SolutionEdits.model_validate(
        {"edits": [{"path": path, "old": "", "new": "pass"}]}
    )
    try:
        with pytest.raises(PatchError):
            apply_edits(path_checkout, commit, proposal, {SOURCE})
        verify_clean(path_checkout, commit)
    finally:
        manager.remove_candidate("unsafe")


def test_exact_match_and_syntax_rejections(saved):
    manager, _ = saved
    worktree = manager.create_candidate("invalid")
    commit = manager.read_pin().base_commit
    try:
        with pytest.raises(PatchError, match="exactly once"):
            apply_edits(
                worktree,
                commit,
                SolutionEdits.model_validate(_edit("absent")),
                {SOURCE},
            )
        with pytest.raises(SourceSyntaxError):
            apply_edits(
                worktree,
                commit,
                SolutionEdits.model_validate(_edit(new="return (")),
                {SOURCE},
            )
        original = (worktree / SOURCE).read_text()
        definition = next(
            line for line in original.splitlines() if line.startswith("def ")
        )
        name = definition.split("(", 1)[0].removeprefix("def ")
        with pytest.raises(PatchError, match="shadowing top-level definition"):
            apply_edits(
                worktree,
                commit,
                SolutionEdits.model_validate(
                    _edit(original, original + f"\n\ndef {name}():\n    return None\n")
                ),
                {SOURCE},
            )
        verify_clean(worktree, commit)
    finally:
        manager.remove_candidate("invalid")


@pytest.mark.parametrize(
    ("group", "node", "category"),
    [
        ("feature", FEATURE_ID, "feature_behavior"),
        ("feature", COMPAT_ID, "backward_compatibility"),
        ("regression", REGRESSION_ID, "regression"),
    ],
)
def test_required_test_failures(approved, group, node, category):
    manager, _, phase5 = approved
    inputs = load_phase5(phase5, manager.read_pin().base_commit, [REGRESSION_ID])
    runs = _passing()
    runs[group].outcomes[node] = [
        {"phase": "setup", "outcome": "skipped", "xfail": False}
    ]
    assert category in verify_results(runs, inputs)["categories"]


def test_mocked_workflow_repairs_and_replays_patch(approved):
    manager, discovery, phase5 = approved
    snapshot = {
        p.relative_to(phase5): p.read_bytes() for p in phase5.rglob("*") if p.is_file()
    }
    model = FakeModel(map(json.dumps, [_edit(new="return 'wrong'"), _edit()]))
    runner = MockSolutionRunner()
    out = solve_candidate(manager, phase5, discovery, model, runner=runner)
    report = json.loads((out / "solution_report.json").read_text())
    patch = (out / "solution.patch").read_bytes()
    assert report["passed"] and report["patch_applies"] and report["repair_count"] == 1
    assert report["patch_sha256"] == checksum(patch)
    assert report["changed_files"] == [SOURCE]
    assert len(set(runner.worktrees)) == 3
    assert not any(p.exists() for p in runner.worktrees)
    assert _suite().python_code not in model.prompts[0]
    assert "feature_behavior" in model.prompts[1]
    assert all((out / "replay" / f"{name}.log").is_file() for name in _runs())
    assert snapshot == {
        p.relative_to(phase5): p.read_bytes() for p in phase5.rglob("*") if p.is_file()
    }
    temp = manager.create_candidate("applicability")
    try:
        assert check_patch(temp, manager.read_pin().base_commit, patch)
    finally:
        manager.remove_candidate("applicability")


@pytest.mark.parametrize(
    ("responses", "budget", "error"),
    [
        (["{}"], 2, "model_output"),
        ([json.dumps(_edit("no matching context"))] * 3, 2, "patch_application"),
        ([json.dumps(_edit())], 0, "feature_behavior"),
    ],
)
def test_failure_and_budget_exhaustion(approved, responses, budget, error):
    manager, discovery, phase5 = approved
    model = FakeModel(responses)
    out = solve_candidate(
        manager,
        phase5,
        discovery,
        model,
        max_repairs=budget,
        runner=MockSolutionRunner(False),
    )
    report = json.loads((out / "solution_report.json").read_text())
    assert not report["passed"] and not (out / "solution.patch").exists()
    assert report["attempts"][-1]["verification"]["categories"] == [error]
    assert len(report["attempts"]) == len(responses)


def test_new_source_is_included_in_patch(saved):
    manager, _ = saved
    checkout = manager.create_candidate("new-module")
    commit = manager.read_pin().base_commit
    code = SolutionEdits.model_validate(
        {
            "edits": [
                {
                    "path": SOURCE,
                    "old": "def report_mode",
                    "new": "from .ranking import rank\n\ndef report_mode",
                },
                {
                    "path": "src/click/ranking.py",
                    "old": "",
                    "new": "def rank():\n    return 'detailed'\n",
                },
            ]
        }
    )
    try:
        patch, changed = apply_edits(checkout, commit, code, {SOURCE})
        assert changed == [SOURCE, "src/click/ranking.py"]
        assert b"new file mode 100644" in patch
    finally:
        git(manager.repo, "worktree", "remove", "--force", str(checkout))


@pytest.mark.parametrize("anchor", ["report_mode", "missing_definition"])
def test_top_level_insertion_preserves_exact_existing_source(saved, anchor):
    manager, _ = saved
    checkout = manager.create_candidate("named-anchor")
    commit = manager.read_pin().base_commit
    target = checkout / SOURCE
    original = target.read_bytes()
    addition = b"def another_report():\n    return 'detailed'\n"
    edits = SolutionEdits.model_validate(
        {
            "edits": [
                {
                    "path": SOURCE,
                    "old": "",
                    "after_symbol": anchor,
                    "new": addition.decode(),
                }
            ]
        }
    )
    try:
        if anchor == "missing_definition":
            with pytest.raises(PatchError, match="must exist exactly once"):
                apply_edits(checkout, commit, edits, {SOURCE})
            verify_clean(checkout, commit)
        else:
            patch, paths = apply_edits(checkout, commit, edits, {SOURCE})
            assert paths == [SOURCE]
            assert b"+def another_report():" in patch
            assert target.read_bytes().replace(b"\n\n" + addition, b"", 1) == original
    finally:
        git(manager.repo, "worktree", "remove", "--force", str(checkout))


def test_identical_failed_solution_edits_do_not_repeat_docker_verification(approved):
    manager, discovery, phase5 = approved
    model = FakeModel(map(json.dumps, [_edit(), _edit()]))
    runner = MockSolutionRunner(False)
    output = solve_candidate(
        manager, phase5, discovery, model, max_repairs=1, runner=runner
    )
    report = json.loads((output / "solution_report.json").read_text())
    first, second = report["attempts"]
    assert not report["passed"] and len(runner.worktrees) == 1
    assert second["reused_failed_verification_from"] == 1
    assert second["verification"] == first["verification"]
    assert not (output / "solution.patch").exists()
