"""Conservative local artifact inventory and explicitly selected maintenance."""

import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
from pathlib import Path

CACHE_PATHS = (
    ".pytest_cache",
    ".ruff_cache",
    "src/task_factory/__pycache__",
    "tests/__pycache__",
)
HISTORICAL = re.compile(r"workspace/(?:feature-review|phase[5678]-candidate)-[\w-]+")


def _path(root: Path, relative: str) -> Path:
    path = Path(relative)
    if path.is_absolute() or ".." in path.parts or not path.parts:
        raise ValueError("Select a path relative to the project root")
    current = root
    for part in path.parts:
        current /= part
        if current.is_symlink():
            raise ValueError(f"Symlink is not allowed: {current.relative_to(root)}")
    return current


def _tracked(root: Path, relative: str) -> bool:
    result = subprocess.check_output(
        ["git", "-C", str(root), "ls-files", "-z", "--", relative]
    )
    return bool(result)


def _files(path: Path):
    if not path.is_dir():
        raise ValueError(f"Expected a directory: {path.name}")
    for item in path.iterdir():
        mode = item.lstat().st_mode
        if stat.S_ISREG(mode):
            yield item
        elif stat.S_ISDIR(mode) and not item.is_mount():
            yield from _files(item)
        else:
            raise ValueError(f"Unsafe entry in selected directory: {item.name}")


def _allocated(path: Path) -> int:
    info = path.lstat()
    if stat.S_ISDIR(info.st_mode) and not path.is_mount():
        return info.st_blocks * 512 + sum(_allocated(item) for item in path.iterdir())
    return info.st_blocks * 512


def _has_reference(root: Path, relative: str) -> bool:
    markers = (
        "report.json",
        "manifest.json",
        ".packaging.json",
        "run.json",
        "run_summary.json",
    )
    needle = relative.encode()

    def unreadable(error: OSError) -> None:
        raise error

    for folder in ("workspace", "outputs", "reports"):
        base = _path(root, folder)
        if not base.exists():
            continue
        for directory, children, files in os.walk(base, onerror=unreadable):
            children[:] = [
                name for name in children if name not in {".git", "upstream-repository"}
            ]
            for name in files:
                if not name.endswith(markers):
                    continue
                path = Path(directory) / name
                if stat.S_ISREG(path.lstat().st_mode) and needle in path.read_bytes():
                    return True
    return False


def _cache_entry(relative: str, file: Path) -> bool:
    name = file.as_posix()
    if relative.endswith("__pycache__"):
        return len(file.parts) == 1 and file.suffix == ".pyc"
    if name in {".gitignore", "CACHEDIR.TAG"}:
        return True
    if relative == ".pytest_cache":
        return name in {
            "README.md",
            "v/cache/lastfailed",
            "v/cache/nodeids",
            "v/cache/stepwise",
        }
    return re.fullmatch(r"\d+(?:\.\d+)+/\d+", name) is not None


def _cache(root: Path, relative: str) -> Path:
    if relative not in CACHE_PATHS or _tracked(root, relative):
        raise ValueError("Select an untracked cache listed by the dry run")
    path = _path(root, relative)
    # Only these factory-local caches are eligible. Workspace data, run state,
    # Git worktrees, package outputs, and dependency environments are excluded.
    if path.is_mount() or any(
        not _cache_entry(relative, file.relative_to(path)) for file in _files(path)
    ):
        raise ValueError("Cache contains an unexpected entry")
    if _has_reference(root, relative):
        raise ValueError("Cache path is referenced by saved run metadata or a report")
    return path


def inventory(root: Path) -> dict:
    root = root.resolve()
    entries = []
    for relative in (
        ".git",
        ".venv",
        "repositories",
        "outputs",
        "reports",
        "archive",
        "workspace/baseline",
        "workspace/repository-analysis.json",
        "workspace/validations",
        "workspace/quality",
        "workspace/runs",
        *CACHE_PATHS,
    ):
        try:
            path = _path(root, relative)
        except ValueError:
            continue
        if path.exists():
            entries.append(
                {
                    "path": relative,
                    "allocated_bytes": _allocated(path),
                    "action": "keep",
                }
            )
    for entry in entries:
        if entry["path"] not in CACHE_PATHS:
            continue
        try:
            _cache(root, entry["path"])
        except (ValueError, OSError):
            continue
        entry.update(
            action="delete_candidate", tracked=False, reason="reproducible cache"
        )
    workspace = _path(root, "workspace")
    if workspace.is_dir():
        for path in sorted(workspace.iterdir()):
            relative = path.relative_to(root).as_posix()
            if (
                HISTORICAL.fullmatch(relative)
                and path.is_dir()
                and not path.is_symlink()
            ):
                entries.append(
                    {
                        "path": relative,
                        "allocated_bytes": _allocated(path),
                        "action": "keep_in_place",
                        "tracked": _tracked(root, relative),
                        "reason": "historical evidence or provenance; archive copies retain originals",
                    }
                )
    runs = workspace / "runs"
    return {
        "project": str(root),
        "entries": entries,
        "protected_runs": sorted(
            path.name
            for path in runs.iterdir()
            if not path.is_symlink() and (path / "run.json").is_file()
        )
        if runs.is_dir() and not runs.is_symlink()
        else [],
    }


def remove_cache(root: Path, relative: str) -> None:
    path = _cache(root.resolve(), relative)
    if not shutil.rmtree.avoids_symlink_attacks:
        raise ValueError("Safe directory removal is unavailable on this platform")
    shutil.rmtree(path)


def _checksums(path: Path) -> dict[str, str]:
    result = {}
    for item in sorted(_files(path)):
        with item.open("rb") as stream:
            result[item.relative_to(path).as_posix()] = hashlib.file_digest(
                stream, "sha256"
            ).hexdigest()
    return result


def archive_copy(root: Path, relative: str) -> Path:
    """Copy historical evidence and keep the source paths valid."""
    root = root.resolve()
    if not HISTORICAL.fullmatch(relative) or _tracked(root, relative):
        raise ValueError("Select an untracked historical workspace artifact")
    source = _path(root, relative)
    if not source.is_dir():
        raise ValueError("Historical artifact directory is missing")
    for item in _files(source):
        if any(
            part in {".git", ".aws", "run.json", ".run.lock"}
            or part.startswith(".env")
            or part.endswith((".key", ".pem", ".sqlite", ".sqlite-wal", ".sqlite-shm"))
            for part in item.relative_to(source).parts
        ):
            raise ValueError(
                "Archive source contains run state, Git metadata or credential files"
            )
    expected = _checksums(source)
    destination = _path(root, f"archive/{relative}")
    manifest = destination.parent / f"{destination.name}.archive.json"
    if manifest.exists() or manifest.is_symlink():
        raise FileExistsError(manifest)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.mkdir()
    # Copy exactly the inventoried files. An incomplete archive has no manifest.
    for name in expected:
        original = _path(source, name)
        target = destination / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(original, target, follow_symlinks=False)
    if _checksums(destination) != expected or _checksums(source) != expected:
        raise ValueError("Archive checksum verification failed; original was retained")
    with manifest.open("x", encoding="utf-8") as stream:
        json.dump(
            {
                "original": relative,
                "archive": str(destination.relative_to(root)),
                "sha256": expected,
                "source_retained": True,
            },
            stream,
            indent=2,
        )
        stream.write("\n")
    return destination
