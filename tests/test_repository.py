import json
from pathlib import Path

import pytest

from task_factory.baseline import inspect_test_dependencies
from task_factory.repository import (
    CLICK_URL,
    RepositoryManager,
    check_patch,
    generate_patch,
    git,
    recent_stable_tags,
    verify_clean,
)


@pytest.fixture
def factory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> RepositoryManager:
    monkeypatch.setenv("GIT_AUTHOR_NAME", "Factory Test")
    monkeypatch.setenv("GIT_AUTHOR_EMAIL", "factory@example.invalid")
    monkeypatch.setenv("GIT_COMMITTER_NAME", "Factory Test")
    monkeypatch.setenv("GIT_COMMITTER_EMAIL", "factory@example.invalid")
    manager = RepositoryManager(tmp_path)
    manager.repo.mkdir(parents=True)
    git(manager.repo, "init", "-q")
    git(manager.repo, "remote", "add", "origin", CLICK_URL)
    (manager.repo / "LICENSE.txt").write_text(
        "source and binary forms\nNeither the name\nAS IS\n"
    )
    (manager.repo / "pyproject.toml").write_text(
        '[dependency-groups]\ntests = ["pytest>=8"]\n'
    )
    (manager.repo / ".gitignore").write_text("*.local\n")
    (manager.repo / "feature.txt").write_text("base\n")
    git(manager.repo, "add", ".")
    git(manager.repo, "commit", "-qm", "base")
    for tag in ("1.9.0", "1.10.0", "2.0.0rc1", "unrelated"):
        git(manager.repo, "tag", "-am", tag, tag)
    git(manager.repo, "switch", "--detach")
    return manager


def test_prepare_pins_highest_stable_tag(factory: RepositoryManager) -> None:
    assert recent_stable_tags(factory.repo) == ["1.10.0", "1.9.0"]
    pin = factory.prepare()
    assert pin.release_tag == "1.10.0"
    assert pin.base_commit == git(factory.repo, "rev-parse", "HEAD")
    assert len(pin.base_commit) == 40
    assert factory.prepare() == factory.read_pin() == pin
    assert inspect_test_dependencies(factory.repo, pin.base_commit) == ["pytest>=8"]


def test_candidates_require_success_for_the_pinned_commit(
    factory: RepositoryManager,
) -> None:
    pin = factory.prepare()
    factory.report.parent.mkdir(parents=True)
    for report in (
        {},
        {"base_commit": pin.base_commit, "passed": False},
        {"base_commit": "0" * 40, "passed": True},
    ):
        factory.report.write_text(json.dumps(report))
        with pytest.raises(ValueError, match="baseline has not passed"):
            factory.create_candidate("first")
    assert not (factory.workspace / "first").exists()


def test_worktrees_and_patches_are_isolated(factory: RepositoryManager) -> None:
    pin = factory.prepare()
    factory.report.parent.mkdir(parents=True)
    factory.report.write_text(
        json.dumps({"base_commit": pin.base_commit, "passed": True})
    )
    with pytest.raises(ValueError, match="Invalid candidate"):
        factory.create_candidate("../outside")
    first = factory.create_candidate("first")
    second = factory.create_candidate("second")
    git(first, "rm", "feature.txt")
    (first / "new.bin").write_bytes(b"\x00\xff")
    original_status = git(first, "status", "--porcelain")
    patch = generate_patch(first, pin.base_commit)
    assert git(first, "status", "--porcelain") == original_status
    assert check_patch(second, pin.base_commit, patch)
    assert not check_patch(second, pin.base_commit, b"invalid patch")
    assert (second / "feature.txt").read_text() == "base\n"
    verify_clean(factory.repo, pin.base_commit)
    with pytest.raises(ValueError, match="Expected a clean checkout"):
        factory.remove_candidate("first")
    (second / "secret.local").touch()
    with pytest.raises(ValueError, match="Expected a clean checkout"):
        factory.remove_candidate("second")
    (second / "secret.local").unlink()
    factory.remove_candidate("second")
    assert not second.exists()


def test_prepare_restores_a_committed_pin_in_a_fresh_clone(
    factory: RepositoryManager, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pin = factory.prepare()
    git(factory.repo, "tag", "3.0.0")

    fresh = RepositoryManager(tmp_path / "fresh")
    fresh.config.parent.mkdir(parents=True)
    fresh.config.write_bytes(factory.config.read_bytes())
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", f"url.{factory.repo.as_uri()}.insteadOf")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", CLICK_URL)
    # Use the raw origin setting so Git's transport rewrite does not redefine the pin.
    assert fresh.prepare() == pin
    verify_clean(fresh.repo, pin.base_commit)
