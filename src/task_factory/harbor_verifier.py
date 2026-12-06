"""Standalone Harbor verifier and pytest result hook, shipped verbatim in tasks."""

import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

import pytest

PHASES = ("setup", "call", "teardown")
FEATURE_PATH = "tests/_task_factory_feature/test_feature.py"
TESTS = Path("/tests")
LOGS = Path("/logs/verifier")
REPOSITORY = Path("/app")
_seen: list[str] = []
_results: dict[str, list[list]] = {}
_failures: dict[str, dict[str, str]] = {}


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    report = outcome.get_result()
    if report.when == "call" and report.failed and call.excinfo is not None:
        _failures[item.nodeid] = {
            "exception": call.excinfo.typename,
            "message": str(call.excinfo.value),
        }


def pytest_collection_finish(session):
    _seen[:] = [item.nodeid for item in session.items]


def pytest_runtest_logreport(report):
    _results.setdefault(report.nodeid, []).append(
        [report.when, report.outcome, hasattr(report, "wasxfail")]
    )


def pytest_sessionfinish(session, exitstatus):
    imported = sys.modules.get("click")
    origin = (
        Path(imported.__file__).resolve() if imported and imported.__file__ else None
    )
    expected = Path.cwd() / "src" / "click"
    Path(os.environ["FACTORY_PYTEST_RESULT"]).write_text(
        json.dumps(
            {
                "exit_code": exitstatus,
                "ids": _seen,
                "outcomes": _results,
                "failures": _failures,
                "click_from_repository": origin is not None
                and origin.is_relative_to(expected),
            }
        )
    )


def _pass(records: list) -> bool:
    return records == [[phase, "passed", False] for phase in PHASES]


def score(
    feature_ids: list[str],
    compatibility_ids: list[str],
    regression_ids: list[str],
    baseline_exceptions: dict,
    feature: dict,
    regression: dict,
) -> dict:
    if not feature_ids:
        raise ValueError("Empty feature manifest")
    for result in (feature, regression):
        if (
            result.get("exit_code") not in (0, 1)
            or result.get("click_from_repository") is not True
            or not result.get("ids")
            or len(result["ids"]) != len(set(result["ids"]))
            or set(result["ids"]) != set(result.get("outcomes", {}))
        ):
            raise ValueError("Invalid pytest execution or wrong Click import location")
    features = feature["outcomes"]
    regressions = regression["outcomes"]
    passed_features = [node for node in feature_ids if _pass(features.get(node, []))]
    failed_compatibility = [
        node for node in compatibility_ids if not _pass(features.get(node, []))
    ]
    failed_regression = [
        node
        for node in regression_ids
        if (
            regressions.get(node) != baseline_exceptions[node]
            if node in baseline_exceptions
            else not _pass(regressions.get(node, []))
        )
    ]
    extra = sorted(
        (set(feature["ids"]) - set(feature_ids + compatibility_ids))
        | (set(regression["ids"]) - set(regression_ids))
    )
    return {
        "status": "completed",
        "reward": 0.0
        if failed_compatibility or failed_regression or extra
        else len(passed_features) / len(feature_ids),
        "passed_features": passed_features,
        "failed_features": [
            node for node in feature_ids if node not in passed_features
        ],
        "failed_compatibility": failed_compatibility,
        "failed_regression": failed_regression,
        "unexpected_ids": extra,
    }


def _load(name: str):
    return json.loads((TESTS / name).read_text(encoding="utf-8"))


def _repository_state(commit: str) -> dict:
    command = ["git", "-C", str(REPOSITORY)]
    head = (
        subprocess.check_output([*command, "rev-parse", "HEAD"], timeout=30)
        .decode()
        .strip()
    )
    diff = subprocess.check_output(
        [
            *command,
            "diff",
            "--binary",
            "--full-index",
            "--no-ext-diff",
            "--no-textconv",
            "--src-prefix=a/",
            "--dst-prefix=b/",
            commit,
            "--",
        ],
        timeout=30,
    )
    untracked = subprocess.check_output(
        [*command, "ls-files", "--others", "--exclude-standard", "-z"], timeout=30
    )
    return {
        "head": head,
        "diff_sha256": hashlib.sha256(diff).hexdigest(),
        "untracked_count": untracked.count(b"\0"),
    }


def _prepare(scratch: Path, commit: str) -> None:
    # Start with original tests and pytest configuration, then overlay the agent's code.
    archive = subprocess.check_output(
        ["git", "-C", str(REPOSITORY), "archive", commit],
        timeout=30,
    )
    with tarfile.open(fileobj=io.BytesIO(archive)) as source:
        source.extractall(scratch, filter="data")
    for relative in ("src/click", "docs"):
        current = REPOSITORY / relative
        if (
            not current.is_dir()
            or current.resolve() != current
            or any(
                entry.is_symlink() or not (entry.is_file() or entry.is_dir())
                for entry in current.rglob("*")
            )
        ):
            raise ValueError(f"Unsafe or missing agent source tree: {relative}")
        target = scratch / relative
        if target.exists():
            shutil.rmtree(target)
        shutil.copytree(
            current, target, ignore=shutil.ignore_patterns("__pycache__", "*.pyc")
        )


def _execute(scratch: Path, name: str, path: str) -> dict:
    result_file = LOGS / f"{name}.json"
    result_file.unlink(missing_ok=True)
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(scratch),
        "LANG": "C.UTF-8",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONPATH": os.pathsep.join((str(scratch / "src"), str(TESTS))),
        "FACTORY_PYTEST_RESULT": str(result_file),
    }
    with (LOGS / f"{name}.log").open("wb") as log:
        run = subprocess.run(
            [
                sys.executable,
                "-m",
                "pytest",
                "-p",
                "verify",
                "-p",
                "no:cacheprovider",
                path,
            ],
            cwd=scratch,
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
            check=False,
            timeout=150,
        )
    if not result_file.is_file():
        raise ValueError(
            f"{name} did not produce pytest evidence (exit {run.returncode})"
        )
    result = json.loads(result_file.read_text())
    if result["exit_code"] != run.returncode or run.returncode not in (0, 1):
        raise ValueError(f"{name} hit an invalid pytest exit ({run.returncode})")
    return result


def main() -> int:
    LOGS.mkdir(parents=True, exist_ok=True)
    reward = LOGS / "reward.txt"
    for path in (reward, LOGS / "rewards.json", LOGS / "verification.json"):
        path.unlink(missing_ok=True)
    try:
        manifest = _load("verification_manifest.json")
        (LOGS / "repository_state.json").write_text(
            json.dumps(_repository_state(manifest["base_commit"])) + "\n"
        )
        with tempfile.TemporaryDirectory(prefix="factory-verifier-") as temporary:
            scratch = Path(temporary)
            _prepare(scratch, manifest["base_commit"])
            regression = _execute(scratch, "regression", "tests")
            feature_path = scratch / FEATURE_PATH
            feature_path.parent.mkdir()
            shutil.copyfile(TESTS / "test_feature.py", feature_path)
            feature = _execute(scratch, "feature", FEATURE_PATH)
        result = score(
            _load("fail_to_pass.json"),
            _load("backward_compatibility.json"),
            _load("pass_to_pass.json"),
            manifest["baseline_exceptions"],
            feature,
            regression,
        )
    except (
        OSError,
        ValueError,
        KeyError,
        subprocess.SubprocessError,
        tarfile.TarError,
    ) as error:
        result = {"status": "invalid_execution", "error": str(error)}
    (LOGS / "verification.json").write_text(json.dumps(result, indent=2) + "\n")
    if result["status"] != "completed":
        return 1
    reward.write_text(f"{result['reward']}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
