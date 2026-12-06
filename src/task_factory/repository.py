"""Manage the pinned Click checkout and isolated candidate worktrees."""

import json
import os
import re
import subprocess
import tempfile
import tomllib
from dataclasses import asdict, dataclass
from pathlib import Path

CLICK_URL = "https://github.com/pallets/click"
STABLE_TAG = re.compile(r"v?(\d+)\.(\d+)\.(\d+)")
SHA = re.compile(r"[0-9a-f]{40}")


def git(repo: Path, *args: str) -> str:
    return subprocess.check_output(["git", "-C", str(repo), *args], text=True).strip()


def recent_stable_tags(repo: Path, limit: int = 10) -> list[str]:
    versions = []
    for tag in git(repo, "tag", "--list").splitlines():
        if match := STABLE_TAG.fullmatch(tag):
            versions.append((tuple(map(int, match.groups())), tag))
    return [tag for _, tag in sorted(versions, reverse=True)[:limit]]


def verify_clean(repo: Path, commit: str) -> None:
    if Path(git(repo, "rev-parse", "--show-toplevel")).resolve() != repo.resolve():
        raise ValueError(f"Expected a Git checkout root: {repo}")
    head = git(repo, "rev-parse", "HEAD")
    branch = git(repo, "branch", "--show-current")
    changes = git(
        repo, "status", "--porcelain=v1", "--untracked-files=all", "--ignored"
    )
    if head != commit or branch or changes:
        raise ValueError(f"Expected a clean checkout at {commit}: {repo}")


@dataclass(frozen=True)
class RepositoryPin:
    url: str
    release_tag: str
    base_commit: str
    license: str
    license_file: str

    def __post_init__(self) -> None:
        if not SHA.fullmatch(self.base_commit) or not STABLE_TAG.fullmatch(
            self.release_tag
        ):
            raise ValueError("Expected a full commit SHA and stable release tag")


class RepositoryManager:
    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.repo = self.root / "repositories" / "click"
        self.workspace = self.root / "workspace"
        self.config = self.root / "configs" / "factory.toml"
        self.report = self.workspace / "baseline" / "report.json"

    def prepare(self) -> RepositoryPin:
        self.repo.parent.mkdir(parents=True, exist_ok=True)
        if not self.repo.exists():
            git(self.root, "clone", "--no-checkout", CLICK_URL, str(self.repo))
        if git(self.repo, "config", "--get", "remote.origin.url") != CLICK_URL:
            raise ValueError("Unexpected Click checkout origin")
        if self.config.exists():
            pin = self.read_pin()
            self._initialize_checkout(pin.base_commit)
            verify_clean(self.repo, pin.base_commit)
            return pin

        tags = recent_stable_tags(self.repo)
        if not tags:
            raise ValueError("No stable Click release tags found")
        tag = tags[0]
        commit = git(self.repo, "rev-parse", "--verify", f"refs/tags/{tag}^{{commit}}")
        license_file = "LICENSE.txt"
        license_text = git(self.repo, "show", f"{commit}:{license_file}")
        if not all(
            phrase in license_text
            for phrase in ("source and binary forms", "Neither the name", "AS IS")
        ):
            raise ValueError("Could not verify Click's BSD-3-Clause license text")
        self._initialize_checkout(commit)
        verify_clean(self.repo, commit)
        pin = RepositoryPin(CLICK_URL, tag, commit, "BSD-3-Clause", license_file)
        self.config.parent.mkdir(parents=True, exist_ok=True)
        self.config.write_text(
            "[repository]\n"
            + "".join(
                f"{key} = {json.dumps(value)}\n" for key, value in asdict(pin).items()
            )
        )
        return pin

    def _initialize_checkout(self, commit: str) -> None:
        # A no-checkout clone reports tracked files missing. Only initialize an empty tree.
        if not any(path.name != ".git" for path in self.repo.iterdir()):
            if git(self.repo, "ls-files"):
                raise ValueError(
                    "Refusing to initialize an existing checkout with missing files"
                )
            git(self.repo, "switch", "--detach", commit)

    def read_pin(self) -> RepositoryPin:
        with self.config.open("rb") as stream:
            return RepositoryPin(**tomllib.load(stream)["repository"])

    def require_baseline(self) -> RepositoryPin:
        pin = self.read_pin()
        if not self.report.is_file():
            raise ValueError("Run the Click baseline before creating candidates")
        report = json.loads(self.report.read_text())
        if (
            report.get("base_commit") != pin.base_commit
            or report.get("passed") is not True
        ):
            raise ValueError("The pinned Click baseline has not passed")
        verify_clean(self.repo, pin.base_commit)
        return pin

    def _candidate_path(self, name: str) -> Path:
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]*", name) or name == "baseline":
            raise ValueError("Invalid candidate name")
        path = self.workspace / name
        if self.workspace.is_symlink() or path.is_symlink():
            raise ValueError("Candidate paths cannot be symlinks")
        return path

    def create_candidate(self, name: str) -> Path:
        pin = self.require_baseline()
        path = self._candidate_path(name)
        if path.exists():
            raise FileExistsError(path)
        self.workspace.mkdir(parents=True, exist_ok=True)
        git(self.repo, "worktree", "add", "--detach", str(path), pin.base_commit)
        verify_clean(path, pin.base_commit)
        return path

    def remove_candidate(self, name: str) -> None:
        path = self._candidate_path(name)
        verify_clean(path, self.read_pin().base_commit)
        git(self.repo, "worktree", "remove", str(path))


def generate_patch(repo: Path, base_commit: str) -> bytes:
    """Capture tracked and non-ignored new files without altering the real index."""
    with tempfile.TemporaryDirectory() as temporary:
        env = {**os.environ, "GIT_INDEX_FILE": str(Path(temporary) / "index")}
        command = ["git", "-C", str(repo)]
        subprocess.run([*command, "read-tree", base_commit], env=env, check=True)
        subprocess.run([*command, "add", "--all"], env=env, check=True)
        return subprocess.check_output(
            [
                *command,
                "diff",
                "--cached",
                "--binary",
                "--full-index",
                "--no-ext-diff",
                "--no-textconv",
                "--src-prefix=a/",
                "--dst-prefix=b/",
                base_commit,
                "--",
            ],
            env=env,
        )


def check_patch(repo: Path, base_commit: str, patch: bytes) -> bool:
    verify_clean(repo, base_commit)
    if not patch:
        return False
    return (
        subprocess.run(
            ["git", "-C", str(repo), "apply", "--check", "--index", "-"],
            input=patch,
            capture_output=True,
        ).returncode
        == 0
    )
