"""Run the standard upstream Click suite in a disposable Linux container."""

import io
import json
import os
import shlex
import subprocess
import tarfile
import tempfile
import tomllib
from pathlib import Path

from task_factory.repository import RepositoryManager, RepositoryPin, git, verify_clean

IMAGE = "task-factory-click-baseline:py312"
COLLECTION_PLUGIN = """
import json
from pathlib import Path

deselected = []


def pytest_deselected(items):
    deselected.extend(item.nodeid for item in items)


def pytest_collection_finish(session):
    Path("/evidence/test_ids.json").write_text(json.dumps({
        "selected": [item.nodeid for item in session.items],
        "deselected": deselected,
    }, indent=2) + "\\n")
"""


def inspect_test_dependencies(repo: Path, commit: str) -> list[str]:
    config = tomllib.loads(git(repo, "show", f"{commit}:pyproject.toml"))
    dependencies = config.get("dependency-groups", {}).get("tests")
    if (
        not isinstance(dependencies, list)
        or not dependencies
        or not all(isinstance(item, str) for item in dependencies)
    ):
        raise ValueError(
            "Expected a flat Click 'tests' dependency group in pyproject.toml"
        )
    return dependencies


def export_source(repo: Path, commit: str, target: Path) -> None:
    target.mkdir()
    archive = subprocess.check_output(["git", "-C", str(repo), "archive", commit])
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        tar.extractall(target, filter="data")


def run_baseline(
    manager: RepositoryManager, pin: RepositoryPin, image: str = IMAGE
) -> dict:
    verify_clean(manager.repo, pin.base_commit)
    manager.report.parent.mkdir(parents=True, exist_ok=True)
    report: dict[str, object] = {
        "base_commit": pin.base_commit,
        "passed": False,
        "image": image,
    }
    # Invalidate any previous successful result before attempting a rerun.
    _write_report(manager.report, report)
    try:
        for name in (
            "baseline.log",
            "test_ids.json",
            "dependencies.json",
            "environment.json",
            "junit.xml",
        ):
            (manager.report.parent / name).unlink(missing_ok=True)
        dependencies = inspect_test_dependencies(manager.repo, pin.base_commit)
        report["test_dependencies"] = dependencies
        with tempfile.TemporaryDirectory(dir=manager.workspace) as temporary:
            staging = Path(temporary)
            source = staging / "source"
            export_source(manager.repo, pin.base_commit, source)
            evidence = staging / "evidence"
            evidence.mkdir()
            (staging / "capture_ids.py").write_text(COLLECTION_PLUGIN)
            image_id = subprocess.check_output(
                ["docker", "image", "inspect", "--format", "{{.Id}}", image], text=True
            ).strip()
            report["image_id"] = image_id
            script = f"""
set -eu
cp -R /input/source /tmp/click
cd /tmp/click
python -m venv /tmp/baseline
. /tmp/baseline/bin/activate
python -m pip install --disable-pip-version-check -e . {shlex.join(dependencies)}
python -m pip list --format=json > /evidence/dependencies.json
python -c 'import json, platform, sys; print(json.dumps({{
    "platform": platform.platform(), "python": sys.version, "os": platform.freedesktop_os_release(),
    "less": __import__("subprocess").check_output(["dpkg-query", "-W", "less"], text=True).strip()
}}, indent=2))' > /evidence/environment.json
PYTHONPATH=/input python -m pytest -p capture_ids --junitxml=/evidence/junit.xml
"""
            command = [
                "docker",
                "run",
                "--rm",
                "--pull=never",
                "--cap-drop=ALL",
                "--security-opt=no-new-privileges",
                "--user",
                f"{os.getuid()}:{os.getgid()}",
                "--env",
                "HOME=/tmp",
                "--mount",
                f"type=bind,src={staging},dst=/input,readonly",
                "--mount",
                f"type=bind,src={evidence},dst=/evidence",
                image_id,
                "sh",
                "-c",
                script,
            ]
            with (manager.report.parent / "baseline.log").open("wb") as log:
                result = subprocess.run(
                    command, stdout=log, stderr=subprocess.STDOUT, check=False
                )
            report["exit_code"] = result.returncode
            for artifact in (
                "test_ids.json",
                "dependencies.json",
                "environment.json",
                "junit.xml",
            ):
                generated = evidence / artifact
                target = manager.report.parent / artifact
                if generated.is_file():
                    generated.replace(target)
                else:
                    target.unlink(missing_ok=True)
            ids = manager.report.parent / "test_ids.json"
            if ids.is_file():
                collection = json.loads(ids.read_text())
                report["selected"] = len(collection["selected"])
                report["deselected"] = len(collection["deselected"])
                report["passed"] = result.returncode == 0 and report["selected"] > 0
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        report["error"] = str(error)
        raise
    finally:
        _write_report(manager.report, report)
    verify_clean(manager.repo, pin.base_commit)
    return report


def _write_report(path: Path, report: dict[str, object]) -> None:
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as stream:
        json.dump(report, stream, indent=2)
        stream.write("\n")
    Path(stream.name).replace(path)
