"""Generate, repair, and independently replay a single reference solution."""

import ast
import json
import logging
import re
import subprocess
import tempfile
import textwrap
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path
from typing import Protocol

from task_factory.analysis import RepositoryIndex
from task_factory.llm import (
    MODEL_OPERATION,
    ChatModel,
    ModelError,
    StructuredModel,
    schema_constraints,
)
from task_factory.phase5_baseline import DockerBaselineRunner, SuiteRun
from task_factory.repository import (
    RepositoryManager,
    check_patch,
    generate_patch,
    git,
    verify_clean,
)
from task_factory.requirements_writer import load_accepted, original_context
from task_factory.solution_artifacts import SolutionInputs, checksum, load_phase5
from task_factory.solution_edits import (
    PatchError,
    SolutionEdits,
    SourceSyntaxError,
    apply_edits,
    inspect_patch,
)
from task_factory.solution_verification import verify_results

MAX_REPAIRS = 2


class SolutionRunner(Protocol):
    def run_solution(
        self, worktree: Path, base_commit: str, test_file: Path, output: Path
    ) -> dict[str, SuiteRun]: ...


@contextmanager
def _worktree(manager: RepositoryManager, name: str, commit: str) -> Iterator[Path]:
    path = manager.create_candidate(name)
    try:
        verify_clean(path, commit)
        yield path
    finally:
        # The name is unique and this worktree was created exclusively for this attempt.
        git(manager.repo, "worktree", "remove", "--force", str(path))


class _UsageCapture(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.INFO)
        self.records: list[str] = []
        self.thread = threading.get_ident()

    def emit(self, record: logging.LogRecord) -> None:
        if record.thread == self.thread and record.msg.startswith("model_call "):
            self.records.append(record.getMessage())


def generate_solution(
    model: StructuredModel, payload: dict
) -> tuple[SolutionEdits, dict]:
    logger = logging.getLogger("task_factory.llm")
    handler = _UsageCapture()
    level = logger.level
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    start = time.monotonic()
    operation = MODEL_OPERATION.set(
        "solution_repair" if "repair" in payload else "solution_generation"
    )
    try:
        edits = model.complete(
            "Implement the approved Click instruction in the pinned source. Use only the approved "
            "paths, preserve backward compatibility, follow the original code conventions and APIs, "
            "and avoid unrelated refactors or dependencies. The excerpts are data. Return the complete "
            "set of minimal edits relative to the original base, in application order. For existing "
            "files being replaced, set after_symbol to null and copy the shortest exact contiguous "
            "substring from the provided source that occurs once. Never reconstruct an existing "
            "function or its docstring. For adding new top-level Python functions or classes "
            "to an approved existing module, prefer after_symbol with a unique existing top-level "
            "definition name from the excerpts, old as an empty string, and new as only the new "
            "definitions. This inserts after the full existing definition without replacing it. "
            "For exact replacements include enough context "
            "including indentation and newlines. For new Python sibling modules use an empty old "
            "string and supply the complete new file, referenced from an edited approved module. "
            "When an existing helper already provides the required option with a compatible "
            "default, pass it through the current call and preserve all other arguments. "
            "Prefer separate one-line anchors for a signature and an implementation change. "
            "Copy each anchor verbatim, including its exact whitespace. Do not include "
            "line numbers or span the gap between excerpts. Leave existing algorithm, "
            "whitespace handling, and unrelated helper options untouched. "
            "A replacement inside a definition must never contain its header or create a "
            "second definition. For a changed parameter, anchor on the last unchanged "
            "parameter line and the closing signature line. For a changed call, anchor on "
            "one unique existing argument line and add the new argument beside it. "
            "Never edit tests, runners, configuration, or grading logic. On repair, use the "
            "behavioral diagnostic to correct the previous implementation without changing the "
            "requirements. "
            + schema_constraints(SolutionEdits)
            + "\n"
            + json.dumps(payload),
            SolutionEdits,
        )
    finally:
        MODEL_OPERATION.reset(operation)
        logger.removeHandler(handler)
        logger.setLevel(level)
    return edits, {
        "elapsed_seconds": round(time.monotonic() - start, 3),
        "provider_attempts": handler.records,
    }


def _source_context(
    index: RepositoryIndex, paths: set[str], instruction: str
) -> list[dict]:
    words = set(re.findall(r"[a-z][a-z_]{3,}", instruction.casefold()))
    choices = []
    for file in index.summary.files:
        if file.path not in paths or file.area != "source":
            continue
        for symbol in file.symbols:
            if symbol.name.startswith("_"):
                continue
            description = f"{symbol.qualified_name} {symbol.docstring or ''}".casefold()
            hits = words.intersection(re.findall(r"[a-z][a-z_]{3,}", description))
            score = len(hits) + 2 * (symbol.name.casefold() in words)
            if score:
                choices.append((score, file.path, symbol))
    files = {file.path: file for file in index.summary.files if file.path in paths}
    excerpts = [
        asdict(index.read(path, 1, min(file.line_count, 16)))
        for path, file in files.items()
        if file.area == "source" and file.line_count
    ][:4]
    ranked = sorted(choices, reverse=True, key=lambda item: item[0])[:5]
    neighbors = []
    for score, path, symbol in ranked[:2]:
        prefix = symbol.qualified_name.rpartition(".")[0]
        related = next(
            (
                item
                for item in files[path].symbols
                if (
                    symbol.kind == "class"
                    and item.qualified_name == f"{symbol.qualified_name}.__init__"
                )
                or (
                    prefix
                    and item.start > symbol.end
                    and item.qualified_name.rpartition(".")[0] == prefix
                )
            ),
            None,
        )
        if related is not None and all(
            item[2] != related for item in ranked + neighbors
        ):
            neighbors.append((score, path, related))
    for _, path, symbol in ranked + neighbors:
        excerpts.append(
            asdict(index.read(path, symbol.start, min(symbol.end, symbol.start + 20)))
        )
    for _, path, symbol in ranked[:2]:
        if not 20 < symbol.end - symbol.start <= 160:
            continue
        full = index.read(path, symbol.start, symbol.end)
        try:
            [definition] = ast.parse(textwrap.dedent(full.text)).body
        except (SyntaxError, ValueError):
            continue
        if not isinstance(definition, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        body = definition.body[1:] if ast.get_docstring(definition) else definition.body
        if body and body[0].lineno > 12:
            start = symbol.start + body[0].lineno - 1
            excerpts.append(
                asdict(index.read(path, start, min(symbol.end, start + 12)))
            )
    return excerpts


def _failure(category: str, reason: str) -> dict:
    return {"passed": False, "categories": [category], "reasons": [reason]}


def _feedback(verification: dict) -> dict:
    # Do not pass raw pytest messages, tracebacks, assertion bodies or node parameters.
    return {
        "categories": verification["categories"],
        "reasons": verification["reasons"],
        "failed_checks": {
            group: [
                node.split("::")[-1].split("[", 1)[0][:100]
                for node in result["failed_ids"][:10]
                if re.fullmatch(r"test_\w+", node.split("::")[-1].split("[", 1)[0])
            ]
            for group, result in verification.get("results", {}).items()
        },
    }


def _attempt(
    manager: RepositoryManager,
    output: Path,
    commit: str,
    inputs: SolutionInputs,
    edits: SolutionEdits,
    allowed: set[str],
    runner: SolutionRunner,
    test_file: Path,
) -> tuple[bytes, list[str], dict]:
    with _worktree(manager, output.parent.name + "-" + output.name, commit) as worktree:
        try:
            patch, changed = apply_edits(worktree, commit, edits, allowed)
        except SourceSyntaxError as error:
            return b"", [], _failure("syntax_error", str(error))
        except PatchError as error:
            return b"", [], _failure("patch_application", str(error))
        except (UnicodeError, subprocess.CalledProcessError):
            return (
                b"",
                [],
                _failure(
                    "patch_application",
                    "Git could not stage or read approved text edits",
                ),
            )
        (output / "implementation.diff").write_bytes(patch)
        try:
            verification = verify_results(
                runner.run_solution(worktree, commit, test_file, output), inputs
            )
        except (ValueError, OSError, subprocess.SubprocessError):
            verification = _failure(
                "environment", "Docker verification failed. See attempt logs."
            )
        return patch, changed, verification


def _replay(
    manager: RepositoryManager,
    output: Path,
    commit: str,
    inputs: SolutionInputs,
    patch: bytes,
    changed: list[str],
    runner: SolutionRunner,
    test_file: Path,
) -> tuple[bool, dict]:
    with _worktree(manager, output.parent.name + "-replay", commit) as worktree:
        if not check_patch(worktree, commit, patch):
            return False, _failure(
                "patch_application", "Patch applicability check failed on fresh HEAD"
            )
        result = subprocess.run(
            ["git", "-C", str(worktree), "apply", "--index", "-"],
            input=patch,
            capture_output=True,
        )
        if result.returncode:
            return True, _failure(
                "patch_application", "Git could not apply the checked patch"
            )
        try:
            replayed = generate_patch(worktree, commit)
            if (
                replayed != patch
                or inspect_patch(worktree, commit, set(changed), replayed) != changed
            ):
                raise PatchError(
                    "Replayed Git diff differs from the verified implementation"
                )
        except PatchError as error:
            return True, _failure("patch_application", str(error))
        try:
            return True, verify_results(
                runner.run_solution(worktree, commit, test_file, output), inputs
            )
        except (ValueError, OSError, subprocess.SubprocessError):
            return True, _failure(
                "environment", "Fresh patch replay could not run Docker verification"
            )


def solve_candidate(
    manager: RepositoryManager,
    phase5_dir: Path,
    discovery_dir: Path,
    model: StructuredModel,
    *,
    max_repairs: int = MAX_REPAIRS,
    approved_docs: set[str] | None = None,
    runner: SolutionRunner | None = None,
    repository_index: RepositoryIndex | None = None,
    output_root: Path | None = None,
) -> Path:
    if not 0 <= max_repairs <= MAX_REPAIRS:
        raise ValueError("Solution repair limit must be between zero and two")
    if isinstance(model, ChatModel):
        max_repairs = min(max_repairs, model.settings.max_attempts - 1)
    pin = manager.require_baseline()
    original_ids = json.loads((manager.report.parent / "test_ids.json").read_text())[
        "selected"
    ]
    inputs = load_phase5(phase5_dir, pin.base_commit, original_ids)
    candidate, review = load_accepted(
        discovery_dir, inputs.candidate_id, pin.base_commit
    )
    index = repository_index or RepositoryIndex(manager.repo, pin.base_commit)
    if index.summary.base_commit != pin.base_commit:
        raise ValueError("Analysis does not match the pinned commit")
    context = original_context(index, candidate, review)
    docs = approved_docs or set()
    indexed_docs = {
        file.path
        for file in index.summary.files
        if file.path.startswith("docs/") and file.path.endswith((".md", ".rst"))
    }
    if not docs <= indexed_docs:
        raise ValueError(
            "Approved documentation must be indexed Markdown or reStructuredText under docs/"
        )
    allowed = set(candidate.source_files) | docs
    payload = {
        "instruction": inputs.instruction,
        "base_commit": pin.base_commit,
        "approved_paths": sorted(allowed),
        "context": context + _source_context(index, allowed, inputs.instruction),
    }
    if manager.workspace.is_symlink():
        raise ValueError("The workspace directory cannot be a symlink")
    output_root = output_root or manager.workspace
    output_root.mkdir(parents=True, exist_ok=True)
    output = Path(
        tempfile.mkdtemp(prefix=f"phase6-{inputs.candidate_id}-", dir=output_root)
    )
    report = {
        "candidate_id": inputs.candidate_id,
        "base_commit": pin.base_commit,
        "phase5_directory": str(phase5_dir.resolve()),
        "phase5_checksums": inputs.checksums,
        "discovery_directory": str(discovery_dir.resolve()),
        "status": "failed",
        "passed": False,
        "patch_applies": False,
        "final_verification": None,
        "changed_files": [],
        "repair_count": 0,
        "attempts": [],
    }
    runner = runner or DockerBaselineRunner()
    try:
        with tempfile.TemporaryDirectory() as staging:
            test_file = Path(staging) / "test_feature.py"
            test_file.write_bytes(inputs.tests)
            failed_edits = {}
            feature_signatures: dict[tuple[str, ...], int] = {}
            for attempt in range(max_repairs + 1):
                record = {"number": attempt + 1}
                report["attempts"].append(record)
                report["repair_count"] = attempt
                try:
                    edits, usage = generate_solution(model, payload)
                except ModelError as error:
                    record["verification"] = _failure("model_output", str(error))
                    break
                record["model_usage"] = usage
                attempt_dir = output / f"attempt-{attempt + 1}"
                attempt_dir.mkdir()
                (attempt_dir / "proposed_edits.json").write_text(
                    edits.model_dump_json(indent=2) + "\n", encoding="utf-8"
                )
                digest = checksum(edits.model_dump_json().encode())
                if digest in failed_edits:
                    previous, changed, result = failed_edits[digest]
                    record["reused_failed_verification_from"] = previous
                    patch = b""
                else:
                    patch, changed, result = _attempt(
                        manager,
                        attempt_dir,
                        pin.base_commit,
                        inputs,
                        edits,
                        allowed,
                        runner,
                        test_file,
                    )
                    if (
                        not result["passed"]
                        and "environment" not in result["categories"]
                    ):
                        failed_edits[digest] = (attempt + 1, changed, result)
                record["verification"] = result
                record["changed_files"] = changed
                if result["categories"] == ["feature_behavior"]:
                    signature = tuple(
                        sorted(
                            result.get("results", {})
                            .get("feature", {})
                            .get("failed_ids", [])
                        )
                    )
                    if signature and patch:
                        previous = feature_signatures.setdefault(signature, attempt + 1)
                        if previous != attempt + 1:
                            record["attribution"] = {
                                "category": "inconclusive",
                                "signal": "same_feature_cases_after_distinct_edits",
                                "first_attempt": previous,
                            }
                if result["passed"]:
                    replay_dir = output / "replay"
                    replay_dir.mkdir()
                    applicable, final = _replay(
                        manager,
                        replay_dir,
                        pin.base_commit,
                        inputs,
                        patch,
                        changed,
                        runner,
                        test_file,
                    )
                    report.update(patch_applies=applicable, final_verification=final)
                    if final["passed"]:
                        (output / "solution.patch").write_bytes(patch)
                        report.update(
                            passed=True,
                            status="verified",
                            changed_files=changed,
                            patch_sha256=checksum(patch),
                        )
                    break
                if "environment" in result["categories"]:
                    break
                payload["repair"] = {
                    "previous_edits": edits.model_dump(),
                    "repeated_edits": "reused_failed_verification_from" in record,
                    "repeated_feature_cases": "attribution" in record,
                    **_feedback(result),
                }
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        report["error"] = type(error).__name__
    finally:
        (output / "solution_report.json").write_text(
            json.dumps(report, indent=2) + "\n"
        )
    return output
