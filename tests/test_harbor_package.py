import json
import os
import tomllib

import pytest
from test_phase6 import MockSolutionRunner, _edit
from test_phase6 import approved as approved
from test_phase6 import saved as saved

from task_factory import harbor_verifier as verifier
from task_factory.harbor_package import package_task
from task_factory.llm import FakeModel
from task_factory.phase6 import solve_candidate
from task_factory.repository import verify_clean


@pytest.fixture
def verified(approved, monkeypatch):
    manager, discovery, phase5 = approved
    phase6 = solve_candidate(
        manager,
        phase5,
        discovery,
        FakeModel([json.dumps(_edit())]),
        runner=MockSolutionRunner(),
    )
    (manager.report.parent / "dependencies.json").write_text(
        '[{"name":"pytest","version":"9.2.0"},{"name":"click","version":"8.5.1"}]'
    )
    monkeypatch.setattr("task_factory.harbor_package.harbor_version", lambda: "0.25.0")
    monkeypatch.setattr("task_factory.harbor_package._validate_harbor", lambda _: None)
    return manager, phase5, phase6


def test_package_artifacts_templates_and_initial_isolation(verified, tmp_path):
    manager, phase5, phase6 = verified
    root = tmp_path / "packages"
    package = package_task(manager, phase5, phase6, root)
    config = tomllib.loads((package / "task.toml").read_text())
    assert config["schema_version"] == "1.4"
    assert config["metadata"]["base_commit"] == manager.read_pin().base_commit
    assert config["metadata"]["license"] == "BSD-3-Clause"
    assert config["verifier"]["network_mode"] == "no-network"
    assert (package / "instruction.md").read_bytes() == (
        phase5 / "instruction.md"
    ).read_bytes()
    assert (package / "solution/solution.patch").read_bytes() == (
        phase6 / "solution.patch"
    ).read_bytes()
    assert (package / "tests/test_feature.py").read_bytes() == (
        phase5 / "tests/test_feature.py"
    ).read_bytes()
    assert json.loads((package / "tests/fail_to_pass.json").read_text())[0].startswith(
        verifier.FEATURE_PATH
    )
    assert (package / "tests/backward_compatibility.json").is_file()
    assert (package / "tests/verify.py").is_file()
    assert set(p.name for p in (package / "environment").iterdir()) == {
        "Dockerfile",
        ".dockerignore",
    }
    assert not list(package.rglob("*.log"))
    dockerfile = (package / "environment/Dockerfile").read_text()
    assert "FROM python:3.12-slim@sha256:" in dockerfile
    assert f"origin {manager.read_pin().base_commit}" in dockerfile
    assert "pytest==9.2.0" in dockerfile
    assert "COPY" not in dockerfile
    assert "git apply" not in dockerfile
    for name in ("solution/solve.sh", "tests/test.sh"):
        assert os.access(package / name, os.X_OK)
        assert b"\r" not in (package / name).read_bytes()
    assert (
        "git apply --check --index /solution/solution.patch"
        in (package / "solution/solve.sh").read_text()
    )
    assert "/logs/verifier/reward.txt" in (package / "tests/test.sh").read_text()
    report = json.loads((root / f"{package.name}.packaging.json").read_text())
    assert report["checks"] == {
        "harbor_config_and_structure": True,
        "patch_applies": True,
    }
    assert "solution/solution.patch" in report["file_checksums"]
    with pytest.raises(FileExistsError):
        package_task(manager, phase5, phase6, root)
    verify_clean(manager.repo, manager.read_pin().base_commit)


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("passed", False, "verification did not pass"),
        ("candidate_id", "candidate-009", "candidate mismatch"),
        ("base_commit", "0" * 40, "base commit"),
        ("phase5_checksums", {}, "exact approved Phase 5"),
        ("patch_sha256", "0" * 64, "patch checksum"),
    ],
)
def test_reject_solution_report_mismatches(verified, tmp_path, field, value, message):
    manager, phase5, phase6 = verified
    path = phase6 / "solution_report.json"
    report = json.loads(path.read_text())
    report[field] = value
    path.write_text(json.dumps(report))
    with pytest.raises(ValueError, match=message):
        package_task(manager, phase5, phase6, tmp_path / "packages")


def test_reject_incomplete_patch_artifact(verified, tmp_path):
    manager, phase5, phase6 = verified
    (phase6 / "solution.patch").unlink()
    with pytest.raises(ValueError, match="Missing or unsafe solution artifact"):
        package_task(manager, phase5, phase6, tmp_path / "packages")


def test_reject_credential_leak_even_when_provenance_matches(verified, tmp_path):
    manager, phase5, phase6 = verified
    instruction = phase5 / "instruction.md"
    instruction.write_text(
        instruction.read_text() + "\napi_key = 'placeholder-credential-abc'\n"
    )
    report_path = phase6 / "solution_report.json"
    report = json.loads(report_path.read_text())
    from hashlib import sha256

    report["phase5_checksums"]["instruction.md"] = sha256(
        instruction.read_bytes()
    ).hexdigest()
    report_path.write_text(json.dumps(report))
    with pytest.raises(ValueError, match="Possible credential.*instruction"):
        package_task(manager, phase5, phase6, tmp_path / "packages")


def _outcome(status="passed", *, xfail=False):
    return [
        ["setup", "passed", False],
        ["call", status, xfail],
        ["teardown", "passed", False],
    ]


def _evidence(outcomes, exit_code=0):
    return {
        "ids": list(outcomes),
        "outcomes": outcomes,
        "exit_code": exit_code,
        "click_from_repository": True,
    }


@pytest.mark.parametrize(
    ("feature", "regression", "reward"),
    [
        ({"f1": _outcome(), "f2": _outcome(), "c": _outcome()}, {"r": _outcome()}, 1.0),
        (
            {"f1": _outcome(), "f2": _outcome("failed"), "c": _outcome()},
            {"r": _outcome()},
            0.5,
        ),
        (
            {"f1": _outcome("failed"), "f2": _outcome("failed"), "c": _outcome()},
            {"r": _outcome()},
            0.0,
        ),
        ({"f1": _outcome(), "c": _outcome()}, {"r": _outcome()}, 0.5),
        (
            {"f1": _outcome(), "f2": _outcome("skipped"), "c": _outcome()},
            {"r": _outcome()},
            0.5,
        ),
        (
            {"f1": _outcome(), "f2": _outcome(), "c": _outcome()},
            {"r": _outcome("failed")},
            0.0,
        ),
        (
            {"f1": _outcome(), "f2": _outcome(), "c": _outcome()},
            {"r": _outcome("skipped")},
            0.0,
        ),
        (
            {"f1": _outcome(), "f2": _outcome(), "c": _outcome("skipped", xfail=True)},
            {"r": _outcome()},
            0.0,
        ),
    ],
)
def test_reward_calculation(feature, regression, reward):
    result = verifier.score(
        ["f1", "f2"], ["c"], ["r"], {}, _evidence(feature), _evidence(regression)
    )
    assert result["reward"] == reward


def test_only_documented_baseline_xfail_is_accepted():
    expected = _outcome("skipped", xfail=True)
    assert (
        verifier.score(
            ["f"],
            [],
            ["r"],
            {"r": expected},
            _evidence({"f": _outcome()}),
            _evidence({"r": expected}),
        )["reward"]
        == 1
    )


@pytest.mark.parametrize("code", [2, 3, 5, 124])
def test_invalid_execution_is_distinct_from_zero_reward(code):
    with pytest.raises(ValueError, match="Invalid pytest execution"):
        verifier.score(
            ["f"],
            [],
            ["r"],
            {},
            _evidence({"f": _outcome()}, code),
            _evidence({"r": _outcome()}),
        )


def test_invalid_verifier_run_removes_stale_rewards(tmp_path, monkeypatch):
    import subprocess

    monkeypatch.setattr(verifier, "LOGS", tmp_path)
    monkeypatch.setattr(verifier, "_load", lambda _: {"base_commit": "test"})

    def timeout(*args):
        raise subprocess.TimeoutExpired("git", 30)

    monkeypatch.setattr(verifier, "_prepare", timeout)
    (tmp_path / "reward.txt").write_text("1.0")
    (tmp_path / "rewards.json").write_text('{"old": 1}')
    assert verifier.main() == 1
    assert not (tmp_path / "reward.txt").exists()
    assert not (tmp_path / "rewards.json").exists()
    assert (
        json.loads((tmp_path / "verification.json").read_text())["status"]
        == "invalid_execution"
    )
