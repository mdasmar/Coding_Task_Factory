"""Execute Harbor 0.25 NOP and Oracle trials and independently decide acceptance."""

import json
import math
import os
import re
import signal
import subprocess
import tempfile
import time
import tomllib
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from task_factory.execution_budget import bounded_timeout
from task_factory.harbor_package import _validate_harbor, harbor_version
from task_factory.harbor_verifier import score
from task_factory.repository import RepositoryManager
from task_factory.solution_artifacts import checksum

Agent = Literal["nop", "oracle"]


class TrialEvidence(BaseModel):
    agent: Agent
    task_name: str | None = None
    trial_id: str | None = None
    trial_name: str | None = None
    trial_directory: str | None = None
    artifact_directory: str
    verifier_status: str = "unverified"
    status: str = "rejected"
    accepted: bool = False
    reward: float | None = None
    elapsed_seconds: float
    trial_seconds: float | None = None
    exit_code: int | None = None
    failures: list[str] = Field(default_factory=list)
    details: list[str] = Field(default_factory=list)
    exception: dict | None = None
    counts: dict = Field(default_factory=dict)
    outcomes: dict = Field(default_factory=dict)
    repository_state: dict | None = None


class ValidationReport(BaseModel):
    package: str
    task_id: str | None = None
    candidate_id: str | None = None
    repository_url: str | None = None
    base_commit: str | None = None
    harbor_version: str | None = None
    package_checksum: str | None = None
    nop: TrialEvidence | None = None
    oracle: TrialEvidence | None = None
    accepted: bool = False
    failures: list[str] = Field(default_factory=list)
    details: list[str] = Field(default_factory=list)
    cleanup: dict = Field(default_factory=dict)
    elapsed_seconds: float = 0


@dataclass(frozen=True)
class Execution:
    exit_code: int | None
    elapsed: float
    started_at: float
    failure: str | None = None


@dataclass(frozen=True)
class PackageEvidence:
    task_id: str
    task_name: str
    candidate_id: str
    base_commit: str
    repository_url: str
    digest: str
    patch_digest: str
    feature_ids: list[str]
    compatibility_ids: list[str]
    regression_ids: list[str]
    manifest: dict


def _json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def inspect_package(package: Path, manager: RepositoryManager) -> PackageEvidence:
    pin = manager.read_pin()
    if not package.is_dir():
        raise ValueError("Task package directory is missing")
    if any(
        path.is_symlink() or not (path.is_file() or path.is_dir())
        for path in package.rglob("*")
    ):
        raise ValueError("Task package includes a symlink or special file")
    metadata = tomllib.loads((package / "task.toml").read_text())
    packaging = _json(package.parent / f"{package.name}.packaging.json")
    task = metadata["metadata"]
    if (
        task["base_commit"] != pin.base_commit
        or packaging["base_commit"] != pin.base_commit
        or task["repository_url"] != pin.url
        or task["task_id"] != package.name
        or task["task_id"] != f"click-{packaging['candidate_id']}"
        or packaging.get("status") != "packaged"
        or not packaging.get("checks", {}).get("patch_applies")
    ):
        raise ValueError(
            "Package identity, pinned commit or packaging status disagrees"
        )
    if (
        metadata.get("steps")
        or metadata.get("artifacts")
        or any(
            metadata.get(section, {}).get("env")
            for section in ("agent", "verifier", "environment", "solution")
        )
        or metadata.get("environment", {}).get("mcp_servers")
        or metadata.get("verifier", {}).get("network_mode") != "no-network"
    ):
        raise ValueError("Unexpected task execution or environment configuration")
    required = {
        "instruction.md",
        "task.toml",
        "environment/Dockerfile",
        "environment/.dockerignore",
        "solution/solution.patch",
        "solution/solve.sh",
        "tests/test.sh",
        "tests/verify.py",
        "tests/test_feature.py",
        "tests/fail_to_pass.json",
        "tests/pass_to_pass.json",
        "tests/backward_compatibility.json",
        "tests/verification_manifest.json",
    }
    files = {
        path.relative_to(package).as_posix(): checksum(path.read_bytes())
        for path in package.rglob("*")
        if path.is_file()
    }
    if set(files) != required or files != packaging.get("file_checksums"):
        raise ValueError(
            "Task package files or checksums disagree with packaging report"
        )
    patch_digest = files["solution/solution.patch"]
    if patch_digest != packaging.get("solution_patch_sha256"):
        raise ValueError("Packaged solution checksum differs from the verified patch")
    feature, compatibility, regression = (
        _json(package / "tests" / f"{name}.json")
        for name in ("fail_to_pass", "backward_compatibility", "pass_to_pass")
    )
    if any(
        not isinstance(group, list) for group in (feature, compatibility, regression)
    ):
        raise ValueError("Test manifests must be lists")
    ids = feature + compatibility + regression
    manifest = _json(package / "tests/verification_manifest.json")
    if (
        not feature
        or not regression
        or not all(isinstance(node, str) and node for node in ids)
        or len(set(ids)) != len(ids)
        or manifest.get("base_commit") != pin.base_commit
        or not set(manifest.get("baseline_exceptions", {})) <= set(regression)
        or set(manifest.get("failure_expectations", {})) != set(feature)
    ):
        raise ValueError("Invalid manifests or missing Phase 8 failure expectations")
    return PackageEvidence(
        task["task_id"],
        metadata["task"]["name"],
        packaging["candidate_id"],
        pin.base_commit,
        pin.url,
        checksum(json.dumps(files, sort_keys=True).encode()),
        patch_digest,
        feature,
        compatibility,
        regression,
        manifest,
    )


def _environment() -> dict[str, str]:
    allowed = {
        "PATH",
        "HOME",
        "USER",
        "LANG",
        "LC_ALL",
        "DOCKER_HOST",
        "DOCKER_CONTEXT",
        "XDG_RUNTIME_DIR",
    }
    return {name: value for name, value in os.environ.items() if name in allowed}


def _docker(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["docker", *args],
        env=_environment(),
        capture_output=True,
        text=True,
        check=True,
        timeout=bounded_timeout(30),
    )


def harbor_command(package: Path, agent: Agent, artifact_dir: Path) -> list[str]:
    return [
        "harbor",
        "run",
        "-p",
        str(package),
        "-a",
        agent,
        "-k",
        "1",
        "-o",
        str(artifact_dir),
        "--no-delete",
        "-y",
    ]


def execute_harbor(
    package: Path, agent: Agent, artifact_dir: Path, timeout: float
) -> Execution:
    artifact_dir.mkdir()
    start = time.monotonic()
    wall = time.time()
    failure = None
    code = None
    with (
        (artifact_dir / "stdout.log").open("wb") as out,
        (artifact_dir / "stderr.log").open("wb") as err,
    ):
        try:
            wait_limit = bounded_timeout(timeout)
            with subprocess.Popen(
                harbor_command(package, agent, artifact_dir),
                cwd=artifact_dir,
                env=_environment(),
                stdout=out,
                stderr=err,
                start_new_session=True,
            ) as process:
                try:
                    code = process.wait(timeout=wait_limit)
                except (KeyboardInterrupt, subprocess.TimeoutExpired) as error:
                    failure = (
                        "interrupted"
                        if isinstance(error, KeyboardInterrupt)
                        else "execution_timeout"
                    )
                    try:
                        os.killpg(process.pid, signal.SIGTERM)
                        code = process.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        os.killpg(process.pid, signal.SIGKILL)
                        code = process.wait()
                    except ProcessLookupError:
                        code = process.wait()
        except OSError:
            failure = "harbor_execution_failure"
    return Execution(code, round(time.monotonic() - start, 3), wall, failure)


def _reject(result: TrialEvidence, category: str, detail: str) -> None:
    if category not in result.failures:
        result.failures.append(category)
    result.details.append(detail)


def _reward(value: object) -> float:
    if (
        type(value) not in (float, int)
        or not math.isfinite(value)
        or not 0 <= value <= 1
    ):
        raise ValueError("Reward must be a finite number from zero to one")
    return float(value)


def _seconds(start: str, end: str) -> float:
    return (datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds()


def parse_trial(
    agent: Agent,
    artifact_dir: Path,
    run: Execution,
    package: Path,
    evidence: PackageEvidence,
) -> TrialEvidence:
    result = TrialEvidence(
        agent=agent,
        artifact_directory=str(artifact_dir),
        elapsed_seconds=run.elapsed,
        exit_code=run.exit_code,
    )
    if run.failure:
        _reject(result, run.failure, "Harbor execution did not complete normally")
    elif run.exit_code != 0:
        _reject(
            result, "harbor_execution_failure", f"Harbor process exited {run.exit_code}"
        )
    try:
        trials = list(artifact_dir.glob("*/*/result.json"))
        if len(trials) != 1:
            raise ValueError("Expected exactly one Harbor trial result")
        path = trials[0]
        trial = _json(path)
        result.trial_directory = str(path.parent)
        result.trial_id = trial["id"]
        result.trial_name = trial["trial_name"]
        result.task_name = trial["task_name"]
        if (
            path.parent.name != result.trial_name
            or result.task_name != evidence.task_name
            or trial["agent_info"]["name"] != agent
            or Path(trial["task_id"]["path"]).resolve() != package
            or trial["config"]["environment"]["type"] != "docker"
            or path.stat().st_mtime + 2 < run.started_at
        ):
            raise ValueError(
                "Harbor trial identity, environment, or freshness disagrees"
            )
        result.trial_seconds = _seconds(trial["started_at"], trial["finished_at"])
        if result.trial_seconds < 0:
            raise ValueError("Harbor trial timestamps are inverted")
        result.exception = trial.get("exception_info")
        directory = path.parent / "verifier"
        if result.exception:
            kind = result.exception.get("exception_type", "")
            if "Timeout" in kind:
                category = "execution_timeout"
            elif any(
                term in kind.casefold()
                for term in ("docker", "environment", "container")
            ) or (trial.get("environment_setup") and not trial.get("agent_execution")):
                category = "environment_failure"
            else:
                category = "harbor_execution_failure"
            _reject(result, category, f"Harbor recorded {kind or 'an exception'}")
        if agent == "oracle" and (path.parent / "agent/exit-code.txt").exists():
            _reject(
                result,
                "patch_application_failure",
                "Harbor Oracle reported a nonzero solution exit",
            )
        if not result.exception and (
            not (trial.get("agent_execution") or {}).get("finished_at")
            or not (trial.get("verifier") or {}).get("finished_at")
        ):
            raise ValueError("Harbor agent or verifier lacks completion evidence")
        status_path = directory / "verification.json"
        if status_path.is_file():
            verifier_status = _json(status_path)
            result.verifier_status = verifier_status["status"]
            if result.verifier_status != "completed":
                error = verifier_status.get("error", "Verifier execution was invalid")
                category = (
                    "execution_timeout"
                    if "timed out" in error.casefold()
                    else "environment_failure"
                )
                if "invalid pytest exit (2)" in error:
                    category = "test_collection_failure"
                _reject(result, category, error)
        rewards = (trial.get("verifier_result") or {}).get("rewards")
        if not isinstance(rewards, dict) or "reward" not in rewards:
            raise ValueError("Harbor trial did not record a reward")
        result.reward = _reward(rewards["reward"])
        job = _json(path.parent.parent / "result.json")
        stats = job["stats"]
        aggregates = [
            (float(value), name)
            for evaluation in stats["evals"].values()
            for value, names in evaluation.get("reward_stats", {})
            .get("reward", {})
            .items()
            for name in names
        ]
        if (
            job.get("n_total_trials") != 1
            or not job.get("finished_at")
            or stats.get("n_completed_trials") != 1
            or aggregates != [(result.reward, result.trial_name)]
        ):
            raise ValueError("Harbor job summary contradicts its trial")
        if result.verifier_status != "completed":
            raise ValueError("Verifier did not record a completed execution")
        reward_path = directory / "reward.txt"
        if reward_path.stat().st_mtime + 2 < run.started_at:
            raise ValueError("Reward file predates this execution")
        if _reward(float(reward_path.read_text())) != result.reward:
            raise ValueError("Reward file and Harbor trial disagree")
        _verify_tests(result, directory, evidence, verifier_status)
        state = _json(directory / "repository_state.json")
        result.repository_state = state
        expected = checksum(b"") if agent == "nop" else evidence.patch_digest
        if state != {
            "head": evidence.base_commit,
            "diff_sha256": expected,
            "untracked_count": 0,
        }:
            _reject(
                result,
                "invalid_baseline" if agent == "nop" else "patch_application_failure",
                "Repository state does not match the expected base or reference patch",
            )
        if agent == "oracle" and not (path.parent / "agent/oracle.txt").is_file():
            _reject(
                result,
                "patch_application_failure",
                "Harbor Oracle solution log is missing",
            )
    except (ValueError, OSError, KeyError, TypeError) as error:
        _reject(result, "invalid_result_artifacts", str(error))
    result.accepted = not result.failures
    result.status = "accepted" if result.accepted else "rejected"
    return result


def _verify_tests(
    result: TrialEvidence, directory: Path, evidence: PackageEvidence, summary: dict
) -> None:
    feature = _json(directory / "feature.json")
    regression = _json(directory / "regression.json")
    actual = score(
        evidence.feature_ids,
        evidence.compatibility_ids,
        evidence.regression_ids,
        evidence.manifest["baseline_exceptions"],
        feature,
        regression,
    )
    if actual != summary or actual["reward"] != result.reward:
        raise ValueError(
            "Computed pytest reward contradicts verifier or Harbor evidence"
        )
    missing = sorted(
        (set(evidence.feature_ids + evidence.compatibility_ids) - set(feature["ids"]))
        | (set(evidence.regression_ids) - set(regression["ids"]))
    )
    result.outcomes = {**actual, "missing_ids": missing}
    result.counts = {
        "feature_required": len(evidence.feature_ids),
        "feature_passed": len(actual["passed_features"]),
        "regression_required": len(evidence.regression_ids),
        "regression_matched": len(evidence.regression_ids)
        - len(actual["failed_regression"]),
        "compatibility_required": len(evidence.compatibility_ids),
        "compatibility_passed": len(evidence.compatibility_ids)
        - len(actual["failed_compatibility"]),
        "regression_recorded_skips_or_xfails": len(
            evidence.manifest["baseline_exceptions"]
        ),
    }
    if missing or actual["unexpected_ids"]:
        _reject(
            result, "test_collection_failure", "Required and collected node IDs differ"
        )
    if actual["failed_regression"]:
        _reject(
            result,
            "regression_failure",
            "Original regression outcomes differ from baseline",
        )
    if actual["failed_compatibility"]:
        _reject(
            result,
            "backward_compatibility_failure",
            "Generated compatibility checks did not pass",
        )
    if result.agent == "oracle":
        if actual["failed_features"] or result.reward != 1.0:
            _reject(
                result,
                "feature_test_failure",
                "Oracle did not pass every required test",
            )
    else:
        if actual["passed_features"] or result.reward != 0.0:
            _reject(
                result,
                "invalid_baseline",
                "NOP unexpectedly passed a feature test or received nonzero reward",
            )
        for node in evidence.feature_ids:
            expected = evidence.manifest["failure_expectations"][node]
            rows = feature["outcomes"].get(node)
            failure = feature.get("failures", {}).get(node, {})
            if (
                rows
                != [
                    ["setup", "passed", False],
                    ["call", "failed", False],
                    ["teardown", "passed", False],
                ]
                or failure.get("exception") != expected["exception"]
                or expected["message"] not in failure.get("message", "")
            ):
                _reject(
                    result,
                    "invalid_baseline",
                    f"NOP did not fail for the approved reason: {node}",
                )


def cleanup_trial(trial: TrialEvidence) -> dict:
    name = trial.trial_name
    if (
        not name
        or not trial.trial_directory
        or not re.fullmatch(r"[A-Za-z0-9_.-]+__[A-Za-z0-9]+", name)
    ):
        return {"status": "skipped", "reason": "No verified trial project identity"}
    if Path(trial.trial_directory).name != name:
        return {
            "status": "skipped",
            "reason": "Trial path differs from project identity",
        }
    project = re.sub(r"[^a-z0-9_-]", "-", (name + "__env").lower())
    if not project[0].isalnum():
        project = "0" + project
    try:
        ids = _docker(
            "ps", "-aq", "--filter", f"label=com.docker.compose.project={project}"
        ).stdout.splitlines()
        if any(not re.fullmatch(r"[a-f0-9]{12,64}", item) for item in ids):
            raise ValueError("Unexpected container identifier")
        if ids:
            _docker("rm", "-f", *ids)
    except (OSError, ValueError, subprocess.SubprocessError):
        return {"status": "failed", "project": project}
    return {"status": "completed", "project": project, "removed_containers": ids}


def validate_task(
    manager: RepositoryManager,
    package: Path,
    output_root: Path,
    *,
    timeout: float = 1200,
    cleanup: bool = False,
) -> Path:
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("Timeout must be a finite positive number")
    package = package.resolve()
    output_root = output_root.resolve()
    if output_root.is_relative_to(package) or output_root.is_relative_to(manager.repo):
        raise ValueError("Validation output must be outside the task and repository")
    output_root.mkdir(parents=True, exist_ok=True)
    prefix = re.sub(r"[^A-Za-z0-9_-]", "-", package.name)[:70]
    directory = Path(tempfile.mkdtemp(prefix=f"phase8-{prefix}-", dir=output_root))
    report = ValidationReport(package=str(package))
    start = time.monotonic()
    prerequisite = "invalid_task_package"
    try:
        evidence = inspect_package(package, manager)
        report.task_id = evidence.task_id
        report.candidate_id = evidence.candidate_id
        report.base_commit = evidence.base_commit
        report.repository_url = evidence.repository_url
        report.package_checksum = evidence.digest
        prerequisite = "harbor_execution_failure"
        report.harbor_version = harbor_version()
        prerequisite = "invalid_task_package"
        _validate_harbor(package)
        prerequisite = "environment_failure"
        _docker("info", "--format", "{{.ServerVersion}}")
        prerequisite = "harbor_execution_failure"
        for agent in ("nop", "oracle"):
            artifacts = directory / agent
            execution = execute_harbor(package, agent, artifacts, timeout)
            trial = parse_trial(agent, artifacts, execution, package, evidence)
            if agent == "nop":
                report.nop = trial
            else:
                report.oracle = trial
            report.failures.extend(trial.failures)
            if (
                cleanup
                and trial.trial_id
                and "invalid_result_artifacts" not in trial.failures
            ):
                report.cleanup[agent] = cleanup_trial(trial)
            if execution.failure == "interrupted":
                break
        if inspect_package(package, manager).digest != evidence.digest:
            report.failures.append("invalid_task_package")
            report.details.append("Task package changed during validation")
        report.accepted = bool(
            not report.failures
            and report.nop
            and report.nop.accepted
            and report.oracle
            and report.oracle.accepted
            and report.nop.trial_id != report.oracle.trial_id
        )
        if (
            report.nop
            and report.oracle
            and report.nop.trial_id == report.oracle.trial_id
        ):
            report.failures.append("invalid_result_artifacts")
            report.details.append(
                "The two checks do not identify independent Harbor trials"
            )
    except (ValueError, KeyError, OSError, subprocess.SubprocessError) as error:
        report.failures.append(prerequisite)
        report.details.append(str(error))
    finally:
        report.elapsed_seconds = round(time.monotonic() - start, 3)
        report.failures = list(dict.fromkeys(report.failures))
        (directory / "validation_report.json").write_text(
            report.model_dump_json(indent=2) + "\n"
        )
        lines = [
            f"# Harbor validation for {report.task_id or package.name}",
            "",
            f"Decision: {'accepted' if report.accepted else 'rejected'}",
            f"Elapsed seconds: {report.elapsed_seconds}",
        ]
        for trial in (report.nop, report.oracle):
            if trial:
                lines.append(
                    f"- {trial.agent.upper()} {trial.status}. Reward {trial.reward}. Counts {trial.counts}."
                )
        lines.extend(f"- {failure}" for failure in report.failures)
        (directory / "summary.md").write_text("\n".join(lines) + "\n")
    return directory
