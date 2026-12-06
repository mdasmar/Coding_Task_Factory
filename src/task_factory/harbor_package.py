"""Package one already verified reference solution for Harbor 0.25.x."""

import json
import re
import subprocess
import tempfile
import tomllib
from pathlib import Path

from task_factory import harbor_verifier
from task_factory.harbor_templates import (
    BUILD_DEPENDENCY,
    PYTHON_IMAGE,
    TEST_SH,
    dockerfile,
    solve_script,
    task_toml,
)
from task_factory.repository import (
    CLICK_URL,
    RepositoryManager,
    check_patch,
    git,
    verify_clean,
)
from task_factory.solution_artifacts import SolutionInputs, checksum, load_phase5

INSTALL = 'uv tool install "harbor==0.25.*"'
CREDENTIAL = re.compile(
    rb"\b(?:sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|AKIA[A-Z0-9]{16})\b"
    rb"|-----BEGIN [A-Z ]*PRIVATE KEY-----"
    rb"|(?i:\b(?:api[_-]?key|access[_-]?token|password|client[_-]?secret)\s*[:=]\s*[\x22\x27][^\x22\x27\s]{16,}[\x22\x27])"
)


def _artifact(directory: Path, name: str) -> bytes:
    path = directory / name
    if not path.is_file() or path.resolve() != directory.resolve() / name:
        raise ValueError(f"Missing or unsafe solution artifact: {name}")
    return path.read_bytes()


def load_solution(
    directory: Path, inputs: SolutionInputs, phase5_dir: Path, commit: str
) -> tuple[bytes, dict]:
    summary = json.loads(_artifact(directory, "solution_report.json"))
    if (
        summary.get("passed") is not True
        or summary.get("status") != "verified"
        or summary.get("patch_applies") is not True
        or summary.get("final_verification", {}).get("passed") is not True
    ):
        raise ValueError("Phase 6 solution verification did not pass")
    if summary.get("candidate_id") != inputs.candidate_id:
        raise ValueError("Phase 5 and Phase 6 candidate mismatch")
    if summary.get("base_commit") != commit:
        raise ValueError("Phase 6 base commit does not match the configured pin")
    # Early reports predate checksumming the supplementary Phase 5 repair copies.
    expected = {
        name for name in inputs.checksums if not name.startswith("tests/attempt-")
    }
    saved = summary.get("phase5_checksums", {})
    if (
        Path(summary.get("phase5_directory", "")).resolve() != phase5_dir.resolve()
        or not expected <= saved.keys()
        or any(inputs.checksums.get(name) != value for name, value in saved.items())
    ):
        raise ValueError("Phase 6 did not use the exact approved Phase 5 artifacts")
    results = summary["final_verification"]["results"]
    for status, ids, count_key in (
        ("feature", inputs.feature_ids, "passed"),
        ("backward_compatibility", inputs.compatibility_ids, "passed"),
        ("regression", inputs.regression_ids, "matched_baseline"),
    ):
        result = results.get(status, {})
        if (
            result.get(count_key) != len(ids)
            or result.get("count") != len(ids)
            or result.get("failed_ids") != []
        ):
            raise ValueError(
                f"Phase 6 final verification failed its recorded {status} counts"
            )
    if summary["final_verification"].get("exit_codes") != {
        "collection": 0,
        "feature": 0,
        "regression": 0,
    }:
        raise ValueError("Phase 6 final pytest exits are incomplete")
    patch = _artifact(directory, "solution.patch")
    if not patch or checksum(patch) != summary.get("patch_sha256"):
        raise ValueError("Solution patch checksum mismatch")
    return patch, summary


def _validate_ids(inputs: SolutionInputs) -> None:
    sets = (inputs.feature_ids, inputs.regression_ids, inputs.compatibility_ids)
    ids = [node for group in sets for node in group]
    if not all(sets[:2]) or len(set(ids)) != len(ids):
        raise ValueError(
            "Required test manifests are empty or contain duplicate node IDs"
        )
    for node in inputs.feature_ids + inputs.compatibility_ids:
        if not node.startswith(harbor_verifier.FEATURE_PATH + "::"):
            raise ValueError(
                "Generated test ID does not match the approved feature file"
            )
    for node in inputs.regression_ids:
        path, delimiter, _ = node.partition("::")
        if not delimiter or not re.fullmatch(
            r"tests/(?:[A-Za-z0-9_-]+/)*[A-Za-z0-9_-]+\.py", path
        ):
            raise ValueError("Invalid original regression node path")


def _patch_scope(repo: Path, patch: bytes, expected: list[str]) -> None:
    run = subprocess.run(
        ["git", "-C", str(repo), "apply", "--numstat", "-z", "-"],
        input=patch,
        capture_output=True,
        check=False,
    )
    seen = []
    if run.returncode or re.search(
        rb"(?m)^(?:new file mode (?!100644$)|old mode |new mode |deleted file mode |GIT binary patch|rename (?:from|to) )",
        patch,
    ):
        raise ValueError("Patch contains invalid, binary, or unsafe Git changes")
    for record in run.stdout.rstrip(b"\0").split(b"\0"):
        fields = record.decode().split("\t", 2)
        if len(fields) != 3 or not fields[0].isdigit() or not fields[1].isdigit():
            raise ValueError("Invalid Git patch numstat")
        name = fields[2]
        if not re.fullmatch(
            r"(?:src/click/(?:[A-Za-z0-9_-]+/)*[A-Za-z0-9_-]+\.py|docs/(?:[A-Za-z0-9_-]+/)*[A-Za-z0-9_-]+\.(?:md|rst))",
            name,
        ):
            raise ValueError(
                "Patch modifies a path outside Click source or documentation"
            )
        seen.append(name)
    if not seen or sorted(seen) != sorted(expected) or len(set(seen)) != len(seen):
        raise ValueError("Patch paths disagree with the verified solution report")


def _dependencies(manager: RepositoryManager) -> list[str]:
    entries = json.loads((manager.report.parent / "dependencies.json").read_text())
    pins = []
    for entry in entries:
        name, version = entry["name"], entry["version"]
        if name.casefold() in {"click", "pip"}:
            continue
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", name) or not re.fullmatch(
            r"[0-9][A-Za-z0-9.+!_-]*", version
        ):
            raise ValueError("Invalid dependency pin in saved baseline")
        pins.append(f"{name}=={version}")
    if not any(pin.casefold().startswith("pytest==") for pin in pins):
        raise ValueError("Saved baseline does not record a pytest version")
    return sorted(set(pins), key=str.casefold)


def harbor_version() -> str:
    try:
        result = subprocess.run(
            ["harbor", "--version"], capture_output=True, text=True, check=True
        )
    except (FileNotFoundError, subprocess.SubprocessError) as error:
        raise ValueError(
            f"Harbor 0.25.x is required. Install with {INSTALL}"
        ) from error
    version = result.stdout.strip()
    if not re.fullmatch(r"0\.25\.\d+", version):
        raise ValueError(f"Harbor 0.25.x is required. Install with {INSTALL}")
    return version


def _validate_harbor(package: Path) -> None:
    result = subprocess.run(
        [
            "harbor",
            "lint",
            "--select",
            "invalid-task-config",
            "--select",
            "unknown-config-field",
            "--select",
            "invalid-task-files",
            "--select",
            "agent-image-test-leak",
            str(package),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode:
        raise ValueError(
            f"Harbor rejected the generated package:\n{result.stdout}{result.stderr}"
        )


def _json(data: object) -> bytes:
    return (json.dumps(data, sort_keys=True, indent=2) + "\n").encode()


def package_task(
    manager: RepositoryManager, phase5_dir: Path, phase6_dir: Path, output_dir: Path
) -> Path:
    version = harbor_version()
    pin = manager.require_baseline()
    if pin.url != CLICK_URL or pin.license != "BSD-3-Clause":
        raise ValueError(
            "Expected the configured Click repository and BSD-3-Clause license"
        )
    license_text = git(manager.repo, "show", f"{pin.base_commit}:{pin.license_file}")
    if not all(
        word in license_text
        for word in ("source and binary forms", "Neither the name", "AS IS")
    ):
        raise ValueError("Could not confirm the configured Click license")
    base_ids = json.loads((manager.report.parent / "test_ids.json").read_text())[
        "selected"
    ]
    inputs = load_phase5(phase5_dir, pin.base_commit, base_ids)
    _validate_ids(inputs)
    patch, verified = load_solution(phase6_dir, inputs, phase5_dir, pin.base_commit)
    _patch_scope(manager.repo, patch, verified["changed_files"])

    if not re.fullmatch(r"candidate-[0-9]{3}", inputs.candidate_id):
        raise ValueError("Unsafe candidate identifier")
    identifier = f"click-{inputs.candidate_id}"
    output_dir = output_dir.resolve()
    if any(
        output_dir.is_relative_to(source.resolve())
        for source in (manager.repo, phase5_dir, phase6_dir)
    ):
        raise ValueError(
            "Task output cannot be inside the repository or source artifacts"
        )
    target = output_dir / identifier
    report_path = output_dir / f"{identifier}.packaging.json"
    if (
        target.exists()
        or target.is_symlink()
        or report_path.exists()
        or report_path.is_symlink()
    ):
        raise FileExistsError(f"Task package or report already exists: {target}")
    dependencies = _dependencies(manager)
    findings = {}
    for node in inputs.regression_ids:
        records = [
            [item["phase"], item["outcome"], item["xfail"]]
            for item in inputs.baseline_regression.outcomes[node]
        ]
        if not harbor_verifier._pass(records):
            findings[node] = records
    names = json.loads((phase5_dir / "feature" / "test_ids.json").read_text())["names"]
    expectations = {
        item["name"]: item
        for item in json.loads((phase5_dir / "test_expectations.json").read_text())[
            "expectations"
        ]
    }
    manifest = {
        "base_commit": pin.base_commit,
        "baseline_exceptions": findings,
        "failure_expectations": {
            node: {
                "exception": expectations[names[node]]["failure_type"],
                "message": expectations[names[node]]["failure_message"],
            }
            for node in inputs.feature_ids
        },
    }
    files = {
        "instruction.md": inputs.instruction.encode(),
        "task.toml": task_toml(
            pin, identifier, inputs.instruction.splitlines()[0][2:]
        ).encode(),
        "environment/Dockerfile": dockerfile(pin, dependencies).encode(),
        "environment/.dockerignore": b"**\n!Dockerfile\n!.dockerignore\n",
        "solution/solution.patch": patch,
        "solution/solve.sh": solve_script(pin.base_commit).encode(),
        "tests/test.sh": TEST_SH.encode(),
        "tests/verify.py": Path(harbor_verifier.__file__).read_bytes(),
        "tests/test_feature.py": inputs.tests,
        "tests/fail_to_pass.json": _json(inputs.feature_ids),
        "tests/pass_to_pass.json": _json(inputs.regression_ids),
        "tests/backward_compatibility.json": _json(inputs.compatibility_ids),
        "tests/verification_manifest.json": _json(manifest),
    }
    for name, content in files.items():
        if CREDENTIAL.search(content):
            raise ValueError(f"Possible credential in package file: {name}")
        if name.endswith(".sh") and (b"\r" in content or not content.endswith(b"\n")):
            raise ValueError(f"Shell script lacks LF line endings: {name}")
    config = tomllib.loads(files["task.toml"].decode())
    if config["metadata"]["base_commit"] != pin.base_commit:
        raise ValueError("Rendered task commit does not match configured pin")
    with tempfile.TemporaryDirectory() as temporary:
        worktree_name = "package-check-" + Path(temporary).name
        worktree = manager.create_candidate(worktree_name)
        try:
            if not check_patch(worktree, pin.base_commit, patch):
                raise ValueError(
                    "Verified solution patch does not apply to the pinned commit"
                )
        finally:
            manager.remove_candidate(worktree_name)

    output_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".package-", dir=output_dir) as temporary:
        package = Path(temporary) / identifier
        for name, content in files.items():
            path = package / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
            if name.endswith(".sh"):
                path.chmod(0o755)
        _validate_harbor(package)
        verify_clean(manager.repo, pin.base_commit)
        report = {
            "status": "packaged",
            "harbor_version": version,
            "candidate_id": inputs.candidate_id,
            "base_commit": pin.base_commit,
            "phase5_directory": str(phase5_dir.resolve()),
            "phase6_directory": str(phase6_dir.resolve()),
            "phase5_checksums": inputs.checksums,
            "solution_patch_sha256": checksum(patch),
            "file_checksums": {
                name: checksum(content) for name, content in files.items()
            },
            "checks": {"harbor_config_and_structure": True, "patch_applies": True},
            "environment": {
                "base_image": PYTHON_IMAGE,
                "pytest_dependency_pins": dependencies,
                "build_dependency": BUILD_DEPENDENCY,
                "dependency_source": str(manager.report.parent / "dependencies.json"),
            },
            "warnings": [
                "Shared verifier mode evaluates the agent checkout.",
                "Official Harbor NOP and Oracle trials have not been run.",
            ],
        }
        package.rename(target)
        with report_path.open("xb") as stream:
            stream.write(_json(report))
    return target
