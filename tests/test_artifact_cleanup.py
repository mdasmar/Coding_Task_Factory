import json
import subprocess

import pytest

from task_factory.artifact_cleanup import archive_copy, inventory, remove_cache
from task_factory.factory_runner import create_run
from task_factory.factory_services import FactoryServices
from task_factory.factory_state import RunOptions
from task_factory.repository import RepositoryManager


@pytest.fixture
def project(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    return tmp_path


def test_inventory_and_cache_removal(project):
    cache = project / ".pytest_cache"
    cache.mkdir()
    (cache / "CACHEDIR.TAG").write_text("fixture")
    before = inventory(project)
    assert any(entry["action"] == "delete_candidate" for entry in before["entries"])
    assert (cache / "CACHEDIR.TAG").exists()
    remove_cache(project, ".pytest_cache")
    assert not cache.exists()


@pytest.mark.parametrize(
    "path",
    [
        "workspace/runs/active",
        "workspace/runs/active/checkpoints.sqlite",
        "workspace/phase5-candidate-004-saved",
        "outputs/tasks/accepted",
        "src",
        "../.pytest_cache",
        "/tmp/.pytest_cache",
    ],
)
def test_protected_paths_are_not_removable(project, path):
    with pytest.raises(ValueError):
        remove_cache(project, path)


def test_tracked_and_symlinked_caches_are_protected(project):
    cache = project / ".ruff_cache"
    cache.mkdir()
    file = cache / "tracked"
    file.write_text("tracked")
    subprocess.run(["git", "-C", str(project), "add", str(file)], check=True)
    with pytest.raises(ValueError):
        remove_cache(project, ".ruff_cache")
    (project / ".pytest_cache").symlink_to(cache, target_is_directory=True)
    with pytest.raises(ValueError, match="Symlink"):
        remove_cache(project, ".pytest_cache")
    assert file.read_text() == "tracked"


def test_archiving_copies_evidence_without_breaking_references(project):
    relative = "workspace/feature-review-historical"
    source = project / relative
    source.mkdir(parents=True)
    original = source / "upstream.json"
    original.write_text("{}\n")
    destination = archive_copy(project, relative)
    assert original.read_bytes() == (destination / original.name).read_bytes()
    manifest = json.loads(destination.with_suffix(".archive.json").read_text())
    assert manifest["original"] == relative
    assert len(manifest["sha256"]["upstream.json"]) == 64
    assert manifest["source_retained"]
    with pytest.raises(FileExistsError):
        archive_copy(project, relative)
    with pytest.raises(ValueError):
        archive_copy(project, "workspace/runs/active")


def test_archive_rejects_linked_content(project):
    relative = "workspace/feature-review-historical"
    source = project / relative
    source.mkdir(parents=True)
    (source / "link").symlink_to(project / "elsewhere")
    with pytest.raises(ValueError, match="Unsafe entry"):
        archive_copy(project, relative)
    assert not (project / "archive").exists()


def test_new_run_evidence_separated_and_legacy_paths_retained(project):
    manager = RepositoryManager(project)
    options = RunOptions()
    root = project / "workspace" / "runs"
    first = create_run(manager, root, options)
    second = create_run(manager, root, options)
    assert first != second
    candidate = {"key": "fixture"}
    first_services = FactoryServices(manager, first, options)
    second_services = FactoryServices(manager, second, options)
    assert first_services._evidence_root(candidate, "tasks").is_relative_to(
        project / "outputs" / "tasks" / "runs" / first.name
    )
    assert second_services._evidence_root(candidate, "validation-0").is_relative_to(
        project / "reports" / "local" / "runs" / second.name
    )
    legacy = root / "legacy"
    services = FactoryServices(manager, legacy, options)
    assert services._evidence_root(candidate, "tasks").is_relative_to(legacy)


def test_referenced_cache_and_unexpected_cache_contents_are_preserved(project):
    cache = project / ".pytest_cache"
    cache.mkdir()
    marker = cache / "CACHEDIR.TAG"
    marker.touch()
    run = project / "workspace" / "runs" / "fixture"
    run.mkdir(parents=True)
    (run / "run.json").write_text(json.dumps({"analysis": str(marker)}))
    with pytest.raises(ValueError, match="referenced"):
        remove_cache(project, ".pytest_cache")
    (cache / "personal-note.txt").touch()
    with pytest.raises(ValueError, match="unexpected"):
        remove_cache(project, ".pytest_cache")
    assert marker.exists()
