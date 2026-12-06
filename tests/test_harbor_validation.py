import json
import os
import time
from types import SimpleNamespace

import pytest
from test_harbor_package import verified as verified
from test_phase6 import approved as approved
from test_phase6 import saved as saved

from task_factory import harbor_validation as hv
from task_factory.harbor_package import harbor_version, package_task
from task_factory.harbor_verifier import score
from task_factory.solution_artifacts import checksum


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data))


def result(outcomes, exit_code=0):
    return {
        "exit_code": exit_code,
        "ids": list(outcomes),
        "outcomes": outcomes,
        "click_from_repository": True,
        "failures": {},
    }


def phases(call="passed", *, xfail=False):
    return [
        ["setup", "passed", False],
        ["call", call, xfail],
        ["teardown", "passed", False],
    ]


def package_evidence():
    return hv.PackageEvidence(
        "click-candidate-007",
        "task-factory/click-candidate-007",
        "candidate-007",
        "a" * 40,
        "https://github.com/pallets/click",
        "b" * 64,
        "c" * 64,
        ["tests/f.py::test_a", "tests/f.py::test_b"],
        ["tests/f.py::test_compat"],
        ["tests/test_orig.py::test_regression"],
        {
            "baseline_exceptions": {},
            "failure_expectations": {
                f"tests/f.py::test_{suffix}": {
                    "exception": "AssertionError",
                    "message": "missing behavior",
                }
                for suffix in ("a", "b")
            },
        },
    )


def trial_fixture(root, task, evidence, agent, mode="normal"):
    started = time.time()
    job_dir = root / "2026-12-01__20-42-52"
    name = f"{task.name}__{agent}10"
    directory = job_dir / name
    feature = result(
        {
            node: phases("failed" if agent == "nop" else "passed")
            for node in evidence.feature_ids
        }
        | {evidence.compatibility_ids[0]: phases()},
        1 if agent == "nop" else 0,
    )
    feature["failures"] = {
        node: {"exception": "AssertionError", "message": "missing behavior"}
        for node in evidence.feature_ids
        if agent == "nop"
    }
    regression = result({evidence.regression_ids[0]: phases()})
    first = evidence.feature_ids[0]
    if mode in {"nop_pass", "partial", "contradictory", "skipped"}:
        feature["outcomes"][first] = phases(
            "passed"
            if mode == "nop_pass"
            else ("skipped" if mode == "skipped" else "failed")
        )
    elif mode == "wrong_failure":
        feature["failures"][first]["exception"] = "ImportError"
    elif mode == "regression":
        regression["outcomes"][evidence.regression_ids[0]] = phases("failed")
    elif mode == "missing":
        feature["ids"].remove(first)
        del feature["outcomes"][first]
    summary = score(
        evidence.feature_ids,
        evidence.compatibility_ids,
        evidence.regression_ids,
        {},
        feature,
        regression,
    )
    amount = summary["reward"]
    if mode == "contradictory":
        amount = 1.0
    elif mode == "invalid_reward":
        amount = 2.0
    write(directory / "verifier/feature.json", feature)
    write(directory / "verifier/regression.json", regression)
    write(directory / "verifier/verification.json", summary)
    write(
        directory / "verifier/repository_state.json",
        {
            "head": evidence.base_commit,
            "diff_sha256": evidence.patch_digest
            if agent == "oracle"
            else checksum(b""),
            "untracked_count": 0,
        },
    )
    reward_file = directory / "verifier/reward.txt"
    reward_file.write_text(str(amount))
    if agent == "oracle":
        (directory / "agent").mkdir()
        (directory / "agent/oracle.txt").touch()
        if mode == "patch":
            (directory / "agent/exit-code.txt").write_text("1")
    timing = {
        "started_at": "2026-12-01T15:12:26Z",
        "finished_at": "2026-12-01T15:12:28Z",
    }
    trial = {
        "id": f"fixture-{agent}",
        "task_name": evidence.task_name,
        "trial_name": name,
        "task_id": {"path": str(task)},
        "agent_info": {"name": agent, "version": "1.0.0"},
        "config": {"environment": {"type": "docker"}},
        "verifier_result": {"rewards": {"reward": amount}},
        "exception_info": None,
        "agent_execution": timing,
        "verifier": timing,
        **timing,
    }
    if mode == "null":
        trial["verifier_result"] = None
    if mode == "environment":
        trial["verifier_result"] = None
        trial["environment_setup"] = timing
        trial["agent_execution"] = None
        trial["exception_info"] = {"exception_type": "DockerBuildError"}
    write(directory / "result.json", trial)
    write(
        job_dir / "result.json",
        {
            "n_total_trials": 1,
            "finished_at": timing["finished_at"],
            "stats": {
                "n_completed_trials": 1,
                "evals": {agent: {"reward_stats": {"reward": {str(amount): [name]}}}},
            },
        },
    )
    if mode == "stale":
        os.utime(reward_file, (started - 100, started - 100))
    elif mode == "corrupt_state":
        write(directory / "verifier/repository_state.json", {})
    return hv.Execution(0, 3.0, started)


@pytest.mark.parametrize(
    ("agent", "mode", "category"),
    [
        ("nop", "normal", None),
        ("oracle", "normal", None),
        ("nop", "regression", "regression_failure"),
        ("nop", "nop_pass", "invalid_baseline"),
        ("nop", "wrong_failure", "invalid_baseline"),
        ("oracle", "partial", "feature_test_failure"),
        ("oracle", "contradictory", "invalid_result_artifacts"),
        ("oracle", "patch", "patch_application_failure"),
        ("oracle", "corrupt_state", "patch_application_failure"),
        ("oracle", "missing", "test_collection_failure"),
        ("oracle", "skipped", "feature_test_failure"),
        ("nop", "null", "invalid_result_artifacts"),
        ("nop", "invalid_reward", "invalid_result_artifacts"),
        ("nop", "stale", "invalid_result_artifacts"),
        ("nop", "environment", "environment_failure"),
    ],
)
def test_harbor_trial_evidence(tmp_path, agent, mode, category):
    evidence = package_evidence()
    task = tmp_path / evidence.task_id
    run = trial_fixture(tmp_path / agent, task, evidence, agent, mode)
    trial = hv.parse_trial(agent, tmp_path / agent, run, task, evidence)
    if category:
        assert not trial.accepted
        assert category in trial.failures
    else:
        assert trial.accepted
        assert trial.reward == (0 if agent == "nop" else 1)
        assert trial.counts["regression_matched"] == 1


def test_missing_trial_is_not_a_zero_reward(tmp_path):
    result = hv.parse_trial(
        "nop", tmp_path, hv.Execution(0, 0, time.time()), tmp_path, package_evidence()
    )
    assert result.reward is None
    assert result.failures == ["invalid_result_artifacts"]


@pytest.mark.parametrize("agent", ["nop", "oracle"])
def test_official_invocation_and_process_logs(tmp_path, monkeypatch, agent):
    fake = tmp_path / "harbor"
    fake.write_text(
        "#!/bin/sh\nprintf 'official stdout'; printf 'stderr' >&2; exit 4\n"
    )
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("AZURE_OPENAI_API_KEY", "never-forward-this")
    assert "AZURE_OPENAI_API_KEY" not in hv._environment()
    target = tmp_path / "output"
    task = tmp_path / "task"
    run = hv.execute_harbor(task, agent, target, 5)
    assert hv.harbor_command(task, agent, target) == [
        "harbor",
        "run",
        "-p",
        str(task),
        "-a",
        agent,
        "-k",
        "1",
        "-o",
        str(target),
        "--no-delete",
        "-y",
    ]
    assert run.exit_code == 4
    assert (target / "stdout.log").read_text() == "official stdout"
    assert (target / "stderr.log").read_text() == "stderr"


def test_timeout_stops_the_process_group(tmp_path, monkeypatch):
    fake = tmp_path / "harbor"
    fake.write_text("#!/bin/sh\n/bin/sleep 30\n")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path))
    run = hv.execute_harbor(tmp_path / "task", "nop", tmp_path / "output", 0.05)
    assert run.failure == "execution_timeout"
    assert run.elapsed < 12


def test_harbor_version_rejects_missing_or_newer(monkeypatch):
    def missing(*args, **kwargs):
        raise FileNotFoundError

    monkeypatch.setattr("task_factory.harbor_package.subprocess.run", missing)
    with pytest.raises(ValueError, match="harbor==0.25"):
        harbor_version()
    monkeypatch.setattr(
        "task_factory.harbor_package.subprocess.run",
        lambda *a, **k: SimpleNamespace(stdout="0.26.0\n"),
    )
    with pytest.raises(ValueError, match="Harbor 0.25.x is required"):
        harbor_version()


def test_only_the_exact_trial_containers_are_removed(tmp_path, monkeypatch):
    calls = []
    container = "a" * 12

    def docker(*args):
        calls.append(args)
        return SimpleNamespace(stdout=container + "\n")

    monkeypatch.setattr(hv, "_docker", docker)
    name = "click-candidate-007__AbC"
    trial = hv.TrialEvidence(
        agent="nop",
        artifact_directory=str(tmp_path),
        trial_name=name,
        trial_directory=str(tmp_path / name),
        elapsed_seconds=0,
    )
    assert hv.cleanup_trial(trial)["removed_containers"] == [container]
    assert calls == [
        (
            "ps",
            "-aq",
            "--filter",
            "label=com.docker.compose.project=click-candidate-007__abc__env",
        ),
        ("rm", "-f", container),
    ]
    trial.trial_name = "../unrelated"
    assert hv.cleanup_trial(trial)["status"] == "skipped"


@pytest.mark.parametrize("mode", ["accepted", "regression", "docker", "corrupted"])
def test_workflow_reports_final_decision(verified, tmp_path, monkeypatch, mode):
    manager, phase5, phase6 = verified
    task = package_task(manager, phase5, phase6, tmp_path / "packages")
    monkeypatch.setattr(hv, "_validate_harbor", lambda _: None)
    monkeypatch.setattr(hv, "harbor_version", lambda: "0.25.0")

    def docker(*args):
        if mode == "docker":
            raise FileNotFoundError("Docker unavailable")
        return SimpleNamespace(stdout="29.10.1")

    monkeypatch.setattr(hv, "_docker", docker)
    evidence = hv.inspect_package(task, manager)
    invoked = []

    def execute(package, agent, artifacts, timeout):
        invoked.append(agent)
        run = trial_fixture(
            artifacts,
            package,
            evidence,
            agent,
            "regression" if mode == "regression" else "normal",
        )
        if mode == "accepted":
            original = evidence.manifest["failure_expectations"]
            directory = next(artifacts.glob("*/*/verifier/feature.json"))
            data = json.loads(directory.read_text())
            data["failures"] = (
                {node: dict(value) for node, value in original.items()}
                if agent == "nop"
                else {}
            )
            write(directory, data)
        return run

    monkeypatch.setattr(hv, "execute_harbor", execute)
    if mode == "corrupted":
        (task / "instruction.md").write_text("unapproved")
    directory = hv.validate_task(manager, task, tmp_path / "validations")
    report = json.loads((directory / "validation_report.json").read_text())
    assert report["accepted"] is (mode == "accepted")
    assert (directory / "summary.md").exists()
    assert invoked == ([] if mode in {"docker", "corrupted"} else ["nop", "oracle"])
    if mode == "docker":
        assert report["failures"] == ["environment_failure"]
    if mode == "corrupted":
        assert report["failures"] == ["invalid_task_package"]


def test_nonzero_harbor_failure_is_recorded(tmp_path):
    run = hv.Execution(2, 1, time.time())
    result = hv.parse_trial("oracle", tmp_path, run, tmp_path, package_evidence())
    assert "harbor_execution_failure" in result.failures
