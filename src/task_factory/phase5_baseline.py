"""Collect and execute feature and regression suites in separate Docker runs."""

import json
import os
import shlex
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from task_factory.baseline import (
    COLLECTION_PLUGIN,
    IMAGE,
    export_source,
    inspect_test_dependencies,
)
from task_factory.execution_budget import bounded_timeout
from task_factory.feature_tests import GeneratedTests
from task_factory.repository import git, verify_clean

FEATURE_PATH = "tests/_task_factory_feature/test_feature.py"
RESULT_PLUGIN = (
    COLLECTION_PLUGIN
    + """

import pytest

outcomes = {}


def pytest_collection_finish(session):
    Path("/evidence/test_ids.json").write_text(json.dumps({
        "selected": [item.nodeid for item in session.items],
        "deselected": deselected,
        "names": {item.nodeid: getattr(item, "originalname", None) for item in session.items},
    }))


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    report = outcome.get_result()
    entry = {"phase": report.when, "outcome": report.outcome,
             "xfail": hasattr(report, "wasxfail")}
    if call.excinfo is not None and report.failed:
        entry["exception"] = call.excinfo.typename
        entry["message"] = str(call.excinfo.value)
        frame = call.excinfo.traceback[-1]
        entry["failure_path"] = str(frame.path)
        entry["failure_line"] = frame.lineno + 1
    outcomes.setdefault(item.nodeid, []).append(entry)


def pytest_sessionfinish(session, exitstatus):
    Path("/evidence/outcomes.json").write_text(json.dumps(outcomes))
"""
)


@dataclass(frozen=True)
class SuiteRun:
    exit_code: int
    selected: list[str]
    names: dict[str, str]
    outcomes: dict[str, list[dict]]


class BaselineRunner(Protocol):
    def run(
        self, worktree: Path, base_commit: str, test_file: Path, output: Path
    ) -> dict[str, SuiteRun]: ...


class BaselineEnvironmentError(ValueError):
    """Docker did not successfully start or run the pytest environment."""


class DockerBaselineRunner:
    def run(
        self, worktree: Path, base_commit: str, test_file: Path, output: Path
    ) -> dict[str, SuiteRun]:
        verify_clean(worktree, base_commit)
        return self._run(worktree, base_commit, test_file, output)

    def run_probe(
        self, worktree: Path, base_commit: str, test_file: Path, output: Path
    ) -> SuiteRun:
        verify_clean(worktree, base_commit)
        return self._run(worktree, base_commit, test_file, output, probe=True)[
            "feature"
        ]

    def run_solution(
        self, worktree: Path, base_commit: str, test_file: Path, output: Path
    ) -> dict[str, SuiteRun]:
        if git(worktree, "rev-parse", "HEAD") != base_commit:
            raise ValueError("Solution worktree does not match the pinned commit")
        return self._run(worktree, base_commit, test_file, output, overlay=worktree)

    def _run(
        self,
        worktree: Path,
        base_commit: str,
        test_file: Path,
        output: Path,
        overlay: Path | None = None,
        *,
        probe: bool = False,
    ) -> dict[str, SuiteRun]:
        dependencies = inspect_test_dependencies(worktree, base_commit)
        with tempfile.TemporaryDirectory() as temporary:
            staging = Path(temporary)
            context = staging / "build"
            context.mkdir()
            export_source(worktree, base_commit, context / "source")
            (context / "Dockerfile").write_text(
                f"FROM {IMAGE}\n"
                "WORKDIR /app\n"
                "COPY source/ /app/\n"
                "RUN mkdir -p /app/tests/_task_factory_feature && "
                "python -m venv /opt/pytest-env && /opt/pytest-env/bin/python "
                f"-m pip install --disable-pip-version-check -e . {shlex.join(dependencies)}\n",
                encoding="utf-8",
            )
            with (output / "docker-build.log").open("wb") as log:
                result = subprocess.run(
                    ["docker", "build", "--quiet", str(context)],
                    stdout=subprocess.PIPE,
                    stderr=log,
                    check=False,
                    timeout=bounded_timeout(600),
                )
                log.write(result.stdout)
            if result.returncode:
                raise BaselineEnvironmentError(
                    "Docker could not build the pinned pytest environment"
                )
            image = result.stdout.decode().strip().splitlines()[-1]
            (output / "docker-image.txt").write_text(image + "\n", encoding="utf-8")
            harness = staging / "harness"
            harness.mkdir()
            (harness / "capture_results.py").write_text(RESULT_PLUGIN, encoding="utf-8")
            return {
                name: self._run_suite(
                    image, harness, test_file, output, name, args, overlay
                )
                for name, args in {
                    "collection": ["--collect-only", FEATURE_PATH],
                    "feature": [FEATURE_PATH],
                    "regression": ["tests"],
                }.items()
                if not probe or name == "feature"
            }

    def _run_suite(
        self,
        image: str,
        harness: Path,
        test_file: Path,
        output: Path,
        name: str,
        args: list[str],
        overlay: Path | None = None,
    ) -> SuiteRun:
        evidence = output / name
        evidence.mkdir()
        command = [
            "docker",
            "run",
            "--rm",
            "--pull=never",
            "--network=none",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            "--read-only",
            "--pids-limit=128",
            "--memory=1g",
            "--tmpfs",
            "/tmp:exec,mode=1777",
            "--user",
            f"{os.getuid()}:{os.getgid()}",
            "--env",
            "HOME=/tmp",
            "--env",
            "PYTHONDONTWRITEBYTECODE=1",
            "--env",
            "PYTHONPATH=/harness",
            "--mount",
            f"type=bind,src={harness},dst=/harness,readonly",
            "--mount",
            f"type=bind,src={evidence},dst=/evidence",
        ]
        if overlay is not None:
            for folder in ("src/click", "docs"):
                path = overlay / folder
                if path.is_dir():
                    command.extend(
                        ["--mount", f"type=bind,src={path},dst=/app/{folder},readonly"]
                    )
        if name != "regression":
            command.extend(
                [
                    "--mount",
                    f"type=bind,src={test_file},dst=/app/{FEATURE_PATH},readonly",
                ]
            )
        with (output / f"{name}.log").open("wb") as log:
            result = subprocess.run(
                [
                    *command,
                    image,
                    "/opt/pytest-env/bin/python",
                    "-m",
                    "pytest",
                    "-p",
                    "capture_results",
                    "-p",
                    "no:cacheprovider",
                    *args,
                ],
                stdout=log,
                stderr=subprocess.STDOUT,
                check=False,
                timeout=bounded_timeout(300),
            )
        if result.returncode < 0 or result.returncode >= 125:
            raise BaselineEnvironmentError(
                f"Docker {name} exited with status {result.returncode}; see {name}.log"
            )
        collected = _read(evidence / "test_ids.json")
        return SuiteRun(
            result.returncode,
            collected.get("selected", []),
            collected.get("names", {}),
            _read(evidence / "outcomes.json"),
        )


def _read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def classify_baseline(
    runs: dict[str, SuiteRun], suite: GeneratedTests, original_ids: list[str]
) -> dict:
    collection, feature, regression = (
        runs[key] for key in ("collection", "feature", "regression")
    )
    errors = []
    failed = []
    passed = []
    if (
        collection.exit_code != 0
        or not collection.selected
        or collection.selected != feature.selected
        or collection.names != feature.names
        or set(collection.selected) != set(collection.names)
        or len(set(collection.selected)) != len(collection.selected)
    ):
        errors.append("Feature collection did not succeed or disagreed with execution")
    expected = {item.name: item for item in suite.expectations}
    if set(collection.names.values()) != set(expected):
        errors.append(
            "Collected pytest functions do not match the generated expectations"
        )
    if feature.exit_code != 1 or set(feature.outcomes) != set(feature.selected):
        errors.append(
            "Feature pytest did not complete with the expected test-failure exit status"
        )
    for node in feature.selected:
        plan = expected.get(feature.names.get(node, ""))
        reports = feature.outcomes.get(node, [])
        if (
            plan is None
            or [item["phase"] for item in reports] != ["setup", "call", "teardown"]
            or reports[0]["outcome"] != "passed"
            or reports[-1]["outcome"] != "passed"
            or any(item["xfail"] for item in reports)
        ):
            errors.append(
                f"Unexpected setup, teardown, skip, or missing outcome for {node}"
            )
            continue
        call = reports[1]
        if (
            plan.baseline == "fail"
            and call["outcome"] == "failed"
            and call.get("exception") == plan.failure_type
            and plan.failure_message in call.get("message", "")
        ):
            failed.append(node)
        elif plan.baseline == "pass" and call["outcome"] == "passed":
            passed.append(node)
        else:
            errors.append(f"Unexpected feature baseline outcome for {node}")
    if not failed:
        errors.append("No feature test showed an intended baseline failure")
    if (
        regression.exit_code != 0
        or not regression.selected
        or set(regression.selected) != set(original_ids)
        or len(regression.selected) != len(original_ids)
        or set(regression.outcomes) != set(regression.selected)
    ):
        errors.append(
            "Original regression suite failed or differed from the recorded selection"
        )
    return {
        "passed": not errors,
        "errors": errors,
        "fail_to_pass": failed,
        "backward_compatibility": passed,
        "pass_to_pass": regression.selected if not errors else [],
        "exit_codes": {name: run.exit_code for name, run in runs.items()},
        "collected_feature_ids": collection.selected,
        "collected_regression_ids": regression.selected,
    }
