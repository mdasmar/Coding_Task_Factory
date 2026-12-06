"""Validate structured source edits before creating an implementation-only Git patch."""

import ast
import re
from collections import Counter
from pathlib import Path, PurePosixPath
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from task_factory.repository import generate_patch, git, verify_clean
from task_factory.requirements_writer import Prose

SAFE_PATH = re.compile(r"[A-Za-z0-9_-]+(?:/[A-Za-z0-9_-]+)*\.[A-Za-z0-9]+")


class SourceEdit(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: Prose
    old: str
    after_symbol: str | None = Field(default=None, pattern=r"^[A-Za-z_]\w*$")
    new: Annotated[str, Field(min_length=1)]


class SolutionEdits(BaseModel):
    model_config = ConfigDict(extra="forbid")

    edits: Annotated[list[SourceEdit], Field(min_length=1, max_length=12)]


class PatchError(ValueError):
    """The proposed edits did not form a permitted patch."""


class SourceSyntaxError(ValueError):
    """An edited Python source file could not be compiled."""


def _plain_definitions(tree: ast.Module) -> Counter[str]:
    return Counter(
        node.name
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
        and not node.decorator_list
    )


def _safe_file(worktree: Path, name: str) -> Path:
    if not SAFE_PATH.fullmatch(name):
        raise PatchError("Unsafe edit path")
    target = worktree / name
    parent = target.parent
    while parent != worktree:
        if parent.is_symlink() or not parent.is_dir():
            raise PatchError(f"Unsafe parent for edit: {name}")
        parent = parent.parent
    if target.is_symlink() or (target.exists() and not target.is_file()):
        raise PatchError(f"Edit target must be a regular file: {name}")
    return target


def _new_module_referenced(name: str, trees: dict[str, ast.AST]) -> bool:
    path = PurePosixPath(name)
    module = ".".join(path.with_suffix("").parts[1:])
    for existing, tree in trees.items():
        parent = ".".join(PurePosixPath(existing).parent.parts[1:])
        for node in ast.walk(tree):
            if isinstance(node, ast.Import) and any(
                alias.name == module for alias in node.names
            ):
                return True
            if isinstance(node, ast.ImportFrom):
                if node.level == 1:
                    prefix = parent + (f".{node.module}" if node.module else "")
                elif node.level == 0:
                    prefix = node.module or ""
                else:
                    continue
                if prefix == module or any(
                    f"{prefix}.{alias.name}" == module for alias in node.names
                ):
                    return True
    return False


def _insert_after_symbol(original: str, anchor: str, addition: str, path: str) -> str:
    definitions = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
    try:
        tree = ast.parse(original)
        inserted = ast.parse(addition)
    except (SyntaxError, ValueError):
        raise SourceSyntaxError(
            f"Invalid Python for symbol insertion in {path}"
        ) from None
    matches = [
        node
        for node in tree.body
        if isinstance(node, definitions) and node.name == anchor
    ]
    named = [node.name for node in inserted.body if isinstance(node, definitions)]
    occupied = {node.name for node in tree.body if isinstance(node, definitions)}
    if len(matches) != 1:
        raise PatchError(
            f"Top-level definition anchor must exist exactly once in {path}: {anchor}"
        )
    if (
        not named
        or len(named) != len(inserted.body)
        or len(set(named)) != len(named)
        or occupied.intersection(named)
    ):
        raise PatchError(
            f"Symbol insertion must introduce distinct top-level definitions in {path}"
        )
    lines = original.splitlines(keepends=True)
    position = matches[0].end_lineno
    assert position is not None
    # Retain all old bytes, including surrounding comments and decorators.
    return (
        "".join(lines[:position])
        + "\n\n"
        + addition.rstrip()
        + "\n"
        + "".join(lines[position:])
    )


def apply_edits(
    worktree: Path, commit: str, proposal: SolutionEdits, authorized: set[str]
) -> tuple[bytes, list[str]]:
    verify_clean(worktree, commit)
    pending: dict[str, str] = {}
    new_paths: set[str] = set()
    source_dirs = {
        PurePosixPath(path).parent
        for path in authorized
        if path.startswith("src/click/")
    }
    for edit in proposal.edits:
        name = edit.path
        target = _safe_file(worktree, name)
        source = name.startswith("src/click/") and name.endswith(".py")
        documentation = name.startswith("docs/") and name.endswith((".md", ".rst"))
        if not (source or documentation):
            raise PatchError(
                f"Path is outside the source and documentation scope: {name}"
            )
        tracked = bool(git(worktree, "ls-files", "--stage", "--", name))
        if tracked and name not in authorized:
            raise PatchError(f"Path is outside the approved scope: {name}")
        if not tracked and not (
            source and PurePosixPath(name).parent in source_dirs and not target.exists()
        ):
            raise PatchError(f"New path is outside the approved scope: {name}")
        if any(ord(char) < 32 and char not in "\n\r\t" for char in edit.new):
            raise PatchError(f"Binary or control characters in edit: {name}")
        if edit.after_symbol is not None:
            if not tracked or not source or edit.old:
                raise PatchError(
                    f"Symbol insertion requires an approved tracked Python file and empty old text: {name}"
                )
            original = (
                pending[name] if name in pending else target.read_bytes().decode()
            )
            pending[name] = _insert_after_symbol(
                original, edit.after_symbol, edit.new, name
            )
        elif not edit.old:
            if tracked or name in pending:
                raise PatchError(f"Creation requires a new path: {name}")
            new_paths.add(name)
            pending[name] = edit.new
        else:
            if not tracked and name not in pending:
                raise PatchError(f"Replacement requires an existing file: {name}")
            original = (
                pending[name] if name in pending else target.read_bytes().decode()
            )
            if original.count(edit.old) != 1:
                raise PatchError(f"Replacement must match exactly once: {name}")
            pending[name] = original.replace(edit.old, edit.new, 1)

    trees = {}
    for name, text in pending.items():
        if name.endswith(".py"):
            try:
                trees[name] = ast.parse(text, filename=name)
                compile(trees[name], name, "exec")
            except (SyntaxError, ValueError) as error:
                raise SourceSyntaxError(
                    f"Invalid Python in {name} at line {getattr(error, 'lineno', None)}"
                ) from None
            original = worktree / name
            before = (
                _plain_definitions(ast.parse(original.read_bytes()))
                if original.exists()
                else Counter()
            )
            for symbol, count in _plain_definitions(trees[name]).items():
                if count > max(1, before[symbol]):
                    raise PatchError(
                        f"Edit introduces a shadowing top-level definition in {name}: {symbol}"
                    )
    for name in sorted(new_paths):
        if not _new_module_referenced(
            name, {p: t for p, t in trees.items() if p in authorized}
        ):
            raise PatchError(
                f"New module must be referenced by an edited approved source file: {name}"
            )
    for name, text in pending.items():
        (worktree / name).write_bytes(text.encode())
    patch = generate_patch(worktree, commit)
    changed = inspect_patch(worktree, commit, set(pending), patch)
    return patch, changed


def inspect_patch(
    worktree: Path, commit: str, allowed: set[str], patch: bytes
) -> list[str]:
    git(worktree, "add", "--", *sorted(allowed))
    changed = git(
        worktree, "diff", "--cached", "--name-only", "--no-renames", commit
    ).splitlines()
    stats = git(
        worktree, "diff", "--cached", "--numstat", "--no-renames", commit
    ).splitlines()
    if (
        not patch
        or not changed
        or not set(changed) <= allowed
        or len(stats) != len(changed)
        or any(line.startswith("-\t") for line in stats)
        or any(
            item.startswith(("D\t", "T\t"))
            for item in git(
                worktree, "diff", "--cached", "--name-status", "--no-renames", commit
            ).splitlines()
        )
    ):
        raise PatchError(
            "Git diff contains an empty, binary, deleted, or unauthorized change"
        )
    return changed
