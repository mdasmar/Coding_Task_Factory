import sqlite3
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import ValidationError
from test_feature_review import draft
from test_phase5 import saved as saved

from task_factory.discovery import DiscoveryFocus, FeatureCandidate
from task_factory.factory_graph import FactoryWorkflow, compile_workflow
from task_factory.factory_journal import Journal
from task_factory.factory_runner import (
    create_run,
    load_identity,
    run_factory,
    run_status,
)
from task_factory.factory_services import FactoryServices, read_json, write_json
from task_factory.factory_state import RunOptions
from task_factory.llm import ChatModel, ModelSettings


class MockServices(FactoryServices):
    def __init__(self, manager, directory, options, modes=None):
        super().__init__(manager, directory, options)
        self.modes = modes or {}
        self.calls = []
        self.all_refs = {}

    def initialize(self):
        pin = self.manager.read_pin()
        return pin.url, pin.base_commit

    def analysis(self, commit):
        path = self.directory / "analysis.json"
        write_json(path, {"base_commit": commit, "files": ["fixture"]})
        return path, False

    def discover(self, commit, count, expected, previous, round_no, accepted_keys):
        self.calls.append(("discovery", round_no, expected, previous))
        if self.modes.get("provider"):
            return self.model().complete("probe", DiscoveryFocus)
        path = self.directory / f"discovery-{round_no}"
        path.mkdir()
        write_json(path / "upstream.json", {"revision": "a" * 40})
        write_json(
            path / "items.json",
            [
                {
                    **draft(i),
                    "candidate_id": f"candidate-{i:03d}",
                    "title": f"Feature {round_no}:{i}",
                    "proposed_behavior": (
                        "Feature behavior 1:1"
                        if i == 2 and self.modes.get("duplicate")
                        else f"Feature behavior {round_no}:{i}"
                    ),
                    "feature_domain": f"Domain {round_no}:{i}",
                }
                for i in range(1, count + 1)
            ],
        )
        return path

    def read_discovery(self, path, commit, expected_upstream=""):
        proposals = [
            FeatureCandidate.model_validate(item)
            for item in read_json(path / "items.json")
        ]
        rejected = self.modes.get("reject_round_one") and path.name == "discovery-1"
        return proposals, [
            SimpleNamespace(
                candidate_id=item.candidate_id,
                accepted=not rejected,
                rejection_reasons=["Existing feature"] if rejected else [],
            )
            for item in proposals
        ]

    @staticmethod
    def approved(current, commit):
        return None

    def phase5(self, current, commit):
        self.calls.append(("phase5", current["key"]))
        if self.modes.pop("interrupt", False):
            raise KeyboardInterrupt
        path = self._candidate_root(current, "phase5-result")
        fail = self.modes.get("baseline") and current["candidate_id"] == "candidate-001"
        write_json(
            path / "baseline_report.json",
            {
                "candidate_id": current["candidate_id"],
                "base_commit": commit,
                "passed": not fail,
                "stage": "test quality" if fail else None,
                "error": "placeholder" if fail else None,
            },
        )
        write_json(
            path / "test_quality_review.json",
            {"attempts": [{}, {}] if self.modes.get("repairs") else [{}]},
        )
        (path / "instruction.md").write_text("mock requirement")
        (path / "feature.py").write_text("mock hidden tests")
        self.all_refs[current["key"]] = path
        return path

    def phase6(self, current, phase5, commit):
        self.calls.append(("phase6", current["key"]))
        assert (phase5 / "feature.py").read_text() == "mock hidden tests"
        path = self._candidate_root(current, "phase6-result")
        fail = self.modes.get("solution") and current["candidate_id"] == "candidate-001"
        write_json(
            path / "solution_report.json",
            {
                "candidate_id": current["candidate_id"],
                "base_commit": commit,
                "passed": not fail,
                "final_verification": {"passed": not fail},
                "attempts": [{"verification": {"categories": ["regression"]}}]
                if fail
                else [],
                "repair_count": 1 if self.modes.get("repairs") else 0,
            },
        )
        return path

    def package(self, current, phase5, phase6):
        if self.modes.get("package") and current["candidate_id"] == "candidate-001":
            raise ValueError("checksum mismatch")
        path = self._candidate_root(current, "package")
        (path / "task.toml").write_text("fixture")
        write_json(path.parent / "package.packaging.json", {"mock": True})
        return path

    @staticmethod
    def check_chain(package, phase5, phase6):
        assert package.is_dir() and phase5.is_dir() and phase6.is_dir()

    def validate(self, current, package, retry):
        self.calls.append(("harbor", current["key"], retry))
        path = (
            self._candidate_root(current, f"validation-{retry}")
            / "validation_report.json"
        )
        kind = (
            self.modes.get("harbor")
            if current["candidate_id"] == "candidate-001"
            else None
        )
        if kind == "transient" and retry:
            kind = None
        issue = "environment_failure" if kind == "transient" else kind
        write_json(
            path,
            {
                "accepted": not kind,
                "failures": [issue] if issue else [],
                "nop": {"exception": {"exception_type": "ConnectionResetError"}}
                if kind == "transient"
                else {},
            },
        )
        return path

    @staticmethod
    def acceptance(package, phase5, phase6, validation):
        assert read_json(validation)["accepted"]
        return {"rewards": {"nop": 0.0, "oracle": 1.0}, "counts": {"mock": True}}


def setup(saved, options=None, modes=None):
    manager, _ = saved
    options = options or RunOptions()
    path = create_run(manager, manager.workspace / "runs", options)
    return path, MockServices(manager, path, options, modes)


@pytest.mark.parametrize("target", [1, 5])
def test_mock_end_to_end_one_and_five_tasks(saved, target):
    path, services = setup(saved, RunOptions(target=target), {"repairs": True})
    report = run_factory(path, services=services)
    assert report["status"] == "completed" and report["accepted_count"] == target
    assert report["new_tasks"] == target and report["reused_tasks"] == 0
    assert len(report["accepted_domains"]) == target
    assert len({task["key"] for task in report["accepted"]}) == target
    assert report["model_calls"] == 0
    assert report["retries"] == {"test_quality": target, "solution": target}
    assert all(Path(item["validation"]).is_file() for item in report["accepted"])
    assert Path(report["checkpoint"]).is_file()
    assert run_status(path)["status"] == "completed"


@pytest.mark.parametrize(
    ("modes", "classification"),
    [
        ({"baseline": True}, "test_quality_failure"),
        ({"solution": True}, "regression"),
        ({"package": True}, "package_integrity"),
        ({"harbor": "invalid_baseline"}, "invalid_baseline"),
        ({"harbor": "feature_test_failure"}, "feature_test_failure"),
        ({"harbor": "environment_failure"}, "environment_failure"),
    ],
)
def test_replaces_failed_candidate_without_reworking_requirements(
    saved, modes, classification
):
    path, services = setup(saved, modes=modes)
    result = run_factory(path, services=services)
    assert result["status"] == "completed" and result["considered"] == 2
    assert result["rejected"][0]["category"] == classification
    assert len([call for call in services.calls if call[0] == "phase5"]) == 2


def test_semantic_fingerprint_and_replenishment(saved):
    path, services = setup(
        saved, RunOptions(target=2), {"duplicate": True, "reject_round_one": True}
    )
    result = run_factory(path, services=services)
    assert result["rounds"] == 2 and result["rejected_count"] == 6
    assert services.calls[1][2] == "a" * 40
    path, services = setup(saved, RunOptions(target=2), {"duplicate": True})
    result = run_factory(path, services=services)
    assert result["rejected"][0]["category"] == "duplicate_feature"


def test_bounded_infrastructure_retry(saved):
    path, services = setup(saved, modes={"harbor": "transient"})
    result = run_factory(path, services=services)
    assert result["accepted_count"] == 1 and result["retries"]["infrastructure"] == 1
    assert len([call for call in services.calls if call[0] == "phase5"]) == 1


def test_budget_exhaustion_is_partial(saved):
    path, services = setup(
        saved, RunOptions(target=2, candidate_budget=6), {"reject_round_one": True}
    )
    result = run_factory(path, services=services)
    assert (
        result["stop_reason"] == "candidate_budget_exhausted"
        and result["status"] == "partial"
    )


def test_resume_and_receipt_integrity(saved):
    path, services = setup(saved, modes={"interrupt": True})
    interrupted = run_factory(path, services=services)
    assert interrupted["status"] == "interrupted"
    assert run_status(path)["pending_nodes"] == ["prepare_requirements_and_tests"]
    finished = run_factory(path, resume=True, services=services)
    assert finished["accepted_count"] == 1
    assert run_factory(path, resume=True, services=services)["accepted_count"] == 1
    assert len([call for call in services.calls if call[0] == "discovery"]) == 1
    (path / "analysis.json").write_text("tampered")
    with pytest.raises(ValueError, match="artifact changed"):
        run_factory(path, resume=True, services=services)


@pytest.mark.parametrize(
    ("code", "budget", "reason", "attempts"),
    [
        (401, 16, "invalid_model_credentials", 1),
        (429, 16, "model_rate_limit_exhausted", 3),
        (429, 10, "insufficient_model_budget_for_discovery_and_candidate", 0),
    ],
)
def test_global_budget_reserves_real_http_attempts(
    saved, monkeypatch, code, budget, reason, attempts
):
    path, services = setup(saved, RunOptions(model_budget=budget), {"provider": True})
    calls = []

    def handle(request):
        calls.append(request)
        return httpx.Response(code)

    service_settings = ModelSettings.load(
        environ={
            "TASK_FACTORY_LLM_MODEL": "fixture",
            "TASK_FACTORY_LLM_API_KEY": "sensitive-fixture-token",
        }
    )
    services._model = ChatModel(service_settings, transport=httpx.MockTransport(handle))
    monkeypatch.setattr("task_factory.llm.time.sleep", lambda _: None)
    report = run_factory(path, services=services)
    assert report["stop_reason"] == reason and report["model_calls"] == attempts
    assert len(calls) == attempts
    for item in (*path.glob("*.json"), Path(report["checkpoint"])):
        assert b"sensitive-fixture-token" not in item.read_bytes()


def test_compile_graph_and_options(saved):
    with pytest.raises(ValidationError):
        RunOptions(target=0)
    with pytest.raises(ValidationError):
        RunOptions(reuse_only=True)
    path, services = setup(saved)
    identity = load_identity(path)
    with sqlite3.connect(":memory:") as db:
        graph = compile_workflow(
            FactoryWorkflow(identity, services, Journal(db, identity.run_id, 0)),
            InMemorySaver(),
        )
        mermaid = graph.get_graph().draw_mermaid()
    assert "handle_failure" in mermaid and "validate_with_harbor" in mermaid


def test_resume_reuses_acceptance_receipt_before_checkpoint(saved, monkeypatch):
    path, services = setup(saved)
    save = Journal.save

    def interrupt_after_receipt(journal, stage, *args):
        save(journal, stage, *args)
        if stage == "accept_candidate":
            raise KeyboardInterrupt

    monkeypatch.setattr(Journal, "save", interrupt_after_receipt)
    report = run_factory(path, services=services)
    assert report["status"] == "interrupted"
    monkeypatch.setattr(Journal, "save", save)
    completed = run_factory(path, resume=True, services=services)
    assert completed["accepted_count"] == 1
    assert (
        len(
            [
                item
                for item in completed["stages"]
                if item["stage"] == "accept_candidate"
            ]
        )
        == 1
    )


def test_saved_artifact_mode_does_not_repeat_any_generation(saved):
    path, services = setup(saved)
    first = run_factory(path, services=services)
    item = first["accepted"][0]
    reuse = RunOptions(
        reuse_only=True,
        model_budget=0,
        discovery=item["discovery"],
        phase5=first["phase5"],
        phase6=first["phase6"],
        package=item["package"],
        validation=item["validation"],
    )
    path, replay = setup(saved, reuse)
    final = run_factory(path, services=replay)
    assert final["status"] == "completed" and final["reused_tasks"] == 1
    assert final["generated"] == final["model_calls"] == final["new_tasks"] == 0
    assert final["reused_candidates"] == 6
    assert replay.calls == []


def test_harbor_interrupt_is_resumable_and_preserves_partial_report(saved, monkeypatch):
    path, mock = setup(saved)
    service = FactoryServices(mock.manager, path, RunOptions())
    candidate = {"key": "fixture"}
    package = path / "task"
    calls = []

    def execute(manager, task, root, **options):
        calls.append(task)
        output = root / f"execution-{len(calls)}"
        output.mkdir()
        write_json(
            output / "validation_report.json",
            {
                "package": str(task),
                "accepted": len(calls) > 1,
                "failures": ["interrupted"] if len(calls) == 1 else [],
            },
        )
        return output

    monkeypatch.setattr("task_factory.factory_services.validate_task", execute)
    with pytest.raises(KeyboardInterrupt):
        service.validate(candidate, package, 0)
    result = service.validate(candidate, package, 0)
    assert read_json(result)["accepted"]
    assert len(calls) == 2
    assert (result.parent.parent / "execution-1" / "validation_report.json").is_file()


def test_graph_reaches_solution_after_real_phase5_quality_repair(saved, monkeypatch):
    import json

    from test_phase5 import CODE, QUALITY, REQUIREMENTS, MockDocker, _suite

    from task_factory.llm import FakeModel
    from task_factory.phase5 import process_candidate

    manager, discovery = saved
    path, services = setup(saved)
    bad = _suite("import gzip\n" + CODE)
    model = FakeModel(
        map(
            json.dumps, [REQUIREMENTS, bad.model_dump(), _suite().model_dump(), QUALITY]
        )
    )

    def prepare(current, commit):
        assert commit == manager.read_pin().base_commit
        output = process_candidate(
            manager,
            discovery,
            current["candidate_id"],
            model,
            MockDocker(),
            output_root=path / "tested-phase5",
        )
        (output / "feature.py").write_text("mock hidden tests")
        return output

    monkeypatch.setattr(services, "phase5", prepare)
    result = run_factory(path, services=services)
    assert result["accepted_count"] == 1
    assert ("phase6", result["accepted"][0]["key"]) in services.calls
    quality = next((path / "tested-phase5").glob("*/test_quality_review.json"))
    attempts = read_json(quality)["attempts"]
    assert [item["approved"] for item in attempts] == [False, True]
    assert "line 1: gzip" in attempts[0]["reasons"][0]
    assert result["retries"]["test_quality"] == 1


def test_baseline_docker_failure_stops_without_rejecting_candidate(saved, monkeypatch):
    path, services = setup(saved)
    original = services.phase5

    def broken(current, commit):
        output = original(current, commit)
        report = output / "baseline_report.json"
        write_json(
            report,
            {
                **read_json(report),
                "passed": False,
                "stage": "baseline execution",
                "error": "Docker daemon unavailable",
                "failure_category": "environment_failure",
            },
        )
        return output

    monkeypatch.setattr(services, "phase5", broken)
    result = run_factory(path, services=services)
    assert result["stop_reason"] == "environment_failure"
    assert not result["rejected"]
    assert all(call[0] != "phase6" for call in services.calls)


@pytest.mark.parametrize("saved_tests", [False, True, "targeted"])
def test_recovered_phase5_reaches_solution_without_discovery_or_requirements(
    saved, monkeypatch, capsys, saved_tests
):
    import json
    import shutil

    from test_phase5 import QUALITY, REQUIREMENTS, MockDocker, _runs, _suite
    from test_targeted_repair import VALID_NEGATIVE, defect, edit, negative_suite

    from task_factory.phase5 import process_candidate
    from task_factory.requirements_writer import FeatureRequirements

    manager, source = saved
    old, _ = setup(saved)
    discovery = old / "discovery-1"
    shutil.copytree(source, discovery)
    snapshot = discovery / "upstream.json"
    write_json(
        snapshot,
        {
            **read_json(snapshot),
            "url": manager.read_pin().url,
            "ref": "refs/heads/main",
        },
    )
    original = FeatureRequirements.model_validate(REQUIREMENTS).markdown()
    item = FeatureCandidate.model_validate(read_json(discovery / "proposals.json")[0])
    ref = FactoryServices.candidate_ref(item, discovery)
    failure = old / "candidates" / ref["key"] / "phase5" / "failed"
    failure.mkdir(parents=True)
    (failure / "instruction.md").write_text(original)
    write_json(
        failure / "baseline_report.json",
        {
            "candidate_id": ref["candidate_id"],
            "base_commit": manager.read_pin().base_commit,
            "passed": False,
            "stage": "test generation",
            "failure_category": "model_timeout",
        },
    )
    if saved_tests:
        report_file = failure / "baseline_report.json"
        write_json(report_file, {**read_json(report_file), "stage": "test quality"})
        attempt = failure / "tests" / "attempt-1"
        attempt.mkdir(parents=True)
        suite = (
            negative_suite()
            if saved_tests == "targeted"
            else _suite().model_copy(
                update={"python_code": _suite().python_code + "\n# Saved draft\n"}
            )
        )
        (attempt / "test_feature.py").write_text(suite.python_code)
        write_json(
            attempt / "test_expectations.json",
            suite.model_dump(exclude={"python_code"}),
        )
        write_json(
            failure / "test_quality_review.json",
            {"attempts": [{"attempt": 1, "assessment": QUALITY}]},
        )
    identity = load_identity(old)
    with sqlite3.connect(identity.checkpoint) as db:
        journal = Journal(db, old.name, 50)
        journal.save("test fixture", 0, {}, [str(discovery), str(failure)], False)
    options = RunOptions(
        discovery=str(discovery),
        phase5=str(failure),
        candidate_budget=1,
        discovery_rounds=0,
    )
    path, services = setup(saved, options)
    monkeypatch.setattr(
        services, "read_discovery", FactoryServices.read_discovery.__get__(services)
    )
    from task_factory.llm import FakeModel

    responses = [_suite().model_dump(), QUALITY]
    if saved_tests == "targeted":
        isolation = defect(
            category="isolation", fixture="isolated_state", allow_imports=True
        )
        changes = [
            edit(VALID_NEGATIVE),
            edit("import functools", "imports", "add_imports"),
            edit(
                "@pytest.fixture(autouse=True)\ndef isolated_state(monkeypatch):\n"
                "    monkeypatch.setitem(shared_state, 'entry', None)\n",
                "isolated_state",
                "add_fixture",
            ),
        ]
        responses = [
            {**QUALITY, "defects": [defect().model_dump(), isolation.model_dump()]},
            {"edits": [item.model_dump() for item in changes]},
            QUALITY,
        ]
    elif saved_tests:
        responses.insert(
            0,
            {
                **QUALITY,
                "findings": [
                    "test_feature catches the missing-API exception and masks the baseline failure"
                ],
            },
        )
    model = FakeModel(map(json.dumps, responses))
    monkeypatch.setattr(services, "_model", model)

    class TargetedBaseline:
        def run(self, worktree, base_commit, test_file, output):
            text = test_file.read_text()
            assert "def isolated_state" in text and VALID_NEGATIVE in text
            runs = _runs()
            for items in runs["feature"].outcomes.values():
                for item in items:
                    if item.get("exception") == "AssertionError":
                        item.update(
                            exception="TypeError",
                            message="got an unexpected keyword argument 'new_option'",
                        )
            return runs

    def prepare(*args, **kwargs):
        runner = TargetedBaseline() if saved_tests == "targeted" else MockDocker()
        result = process_candidate(*args, runner=runner, **kwargs)
        (result / "feature.py").write_text("mock hidden tests")
        return result

    monkeypatch.setattr("task_factory.factory_services.process_candidate", prepare)
    monkeypatch.setattr(services, "phase5", FactoryServices.phase5.__get__(services))
    report = run_factory(path, services=services)
    assert report["accepted_count"] == 1
    assert not any(call[0] == "discovery" for call in services.calls)
    assert any(call[0] == "phase6" for call in services.calls)
    instruction = next((path / "candidates").glob("*/phase5/*/instruction.md"))
    assert instruction.read_text() == original
    if saved_tests == "targeted":
        assert len(model.prompts) == 3
        assert "Return only necessary authorized source edits" in model.prompts[1]
    elif saved_tests:
        assert (
            len(model.prompts) == 3 and "Correct the supplied suite" in model.prompts[1]
        )
    else:
        assert (
            len(model.prompts) == 2
            and "Write one new pytest module" in model.prompts[0]
        )
    assert "verify_baseline completed" in capsys.readouterr().err


@pytest.mark.parametrize("category", ["model_timeout", "model_transport_failure"])
def test_phase5_transport_reports_stage_and_budget_without_rejecting(
    saved, monkeypatch, capsys, category
):
    path, services = setup(saved)
    original = services.phase5

    def timeout(current, commit):
        output = original(current, commit)
        report = output / "baseline_report.json"
        write_json(
            report,
            {
                **read_json(report),
                "passed": False,
                "stage": "test generation",
                "failure_category": category,
                "error": "Model call failed (timeout)",
            },
        )
        return output

    monkeypatch.setattr(services, "phase5", timeout)
    result = run_factory(path, services=services)
    assert result["stop_reason"] == category
    assert not result["rejected"]
    assert not any(call[0] == "phase6" for call in services.calls)
    logs = capsys.readouterr().err
    assert "round=1 candidate-001 Feature 1:1" in logs
    assert f"prepare_requirements_and_tests failed ({category})" in logs
    assert "model remaining=60" in logs and "baseline_report.json" in logs
    assert "verify_baseline completed" not in logs


@pytest.mark.parametrize("diagnosis", ["repair", "inconclusive", "repeated"])
def test_cross_stage_recovery_is_bounded_and_continues(saved, monkeypatch, diagnosis):
    path, services = setup(saved, RunOptions(target=2, model_budget=30))
    original_solution = services.phase6
    attempts = []

    def phase6(current, phase5, commit):
        output = original_solution(current, phase5, commit)
        if current["candidate_id"] == "candidate-001" and (
            not attempts or diagnosis == "repeated"
        ):
            report = read_json(output / "solution_report.json")
            report.update(
                passed=False,
                final_verification=None,
                attempts=[{"verification": {"categories": ["feature_behavior"]}}],
            )
            write_json(output / "solution_report.json", report)
        return output

    def diagnose(current, phase5, phase6, commit):
        attempts.append(current["key"])
        if diagnosis == "inconclusive":
            return None
        recovered = phase5.with_name("recovered-phase5")
        recovered.mkdir()
        for name in ("baseline_report.json", "instruction.md", "feature.py"):
            (recovered / name).write_bytes((phase5 / name).read_bytes())
        return recovered

    def isolated_phase6(current, phase5, commit):
        # Each attempt has its own result directory.
        if phase5.name != "recovered-phase5":
            return phase6(current, phase5, commit)
        original_root = services._candidate_root
        with monkeypatch.context() as context:
            context.setattr(
                services,
                "_candidate_root",
                lambda ref, stage: original_root(ref, f"recovered-{stage}"),
            )
            return phase6(current, phase5, commit)

    monkeypatch.setattr(services, "phase6", isolated_phase6)
    monkeypatch.setattr(services, "diagnose", diagnose)
    report = run_factory(path, services=services)
    assert report["accepted_count"] == 2
    assert len(attempts) == 1
    accepted_ids = {item["candidate_id"] for item in report["accepted"]}
    assert ("candidate-001" in accepted_ids) == (diagnosis == "repair")


def test_incremental_review_defers_unused_candidates(saved, monkeypatch):
    path, services = setup(saved, RunOptions(model_budget=11, discovery_rounds=1))
    old_discover, old_read = services.discover, services.read_discovery
    reviewed = []

    def discover(*args):
        folder = old_discover(*args)
        (folder / "pool.json").write_text("{}")
        return folder

    def receipt_path(pool, ident):
        return path / "candidate-reviews" / pool.name / ident

    def read(directory, commit, revision=""):
        if directory.parent.parent.name == "candidate-reviews":
            proposals, decisions = old_read(
                path / directory.parent.name, commit, revision
            )
            return (
                [item for item in proposals if item.candidate_id == directory.name],
                [item for item in decisions if item.candidate_id == directory.name],
            )
        return old_read(directory, commit, revision)

    def review(pool, ident, *_args, **_kwargs):
        reviewed.append(ident)
        receipt = receipt_path(pool, ident)
        receipt.mkdir(parents=True)
        return receipt

    monkeypatch.setattr(services, "discover", discover)
    monkeypatch.setattr(services, "read_pool", lambda *args: (old_read(*args)[0], []))
    monkeypatch.setattr(services, "read_discovery", read)
    monkeypatch.setattr(services, "review_pending", review)
    monkeypatch.setattr(services, "review_path", receipt_path)
    report = run_factory(path, services=services)
    assert report["accepted_count"] == 1
    assert report["generated"] == 6 and report["reviewed"] == 1
    assert reviewed == ["candidate-001"]
    assert len(report["pool"]) == 5
