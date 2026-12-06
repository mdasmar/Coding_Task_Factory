"""Local run lifecycle, SQLite LangGraph checkpointing, and summaries."""

import fcntl
import os
import re
import sqlite3
import time
from contextlib import closing, contextmanager
from pathlib import Path
from uuid import uuid4

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.errors import GraphRecursionError
from langsmith import tracing_context
from pydantic import TypeAdapter, ValidationError

from task_factory.factory_graph import FactoryWorkflow, compile_workflow
from task_factory.factory_journal import Journal
from task_factory.factory_services import FactoryServices, read_json, write_json
from task_factory.factory_state import FactoryState, RunIdentity, RunOptions
from task_factory.repository import RepositoryManager


@contextmanager
def _locked(directory: Path):
    with (directory / ".run.lock").open("a") as file:
        try:
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise ValueError("Factory run is active in another process") from error
        yield


def _config(identity: RunIdentity) -> dict:
    return {
        "configurable": {"thread_id": identity.run_id},
        "recursion_limit": identity.options.recursion_limit,
    }


def create_run(
    manager: RepositoryManager,
    output: Path,
    options: RunOptions,
    checkpoint: Path | None = None,
) -> Path:
    output = output.resolve()
    if output.is_relative_to(manager.repo) or output.is_relative_to(
        manager.root / ".git"
    ):
        raise ValueError(
            "Run output must be outside the pinned checkout and Git metadata"
        )
    updates = {
        key: str(Path(value).resolve())
        for key in (
            "analysis",
            "legacy_probe",
            "discovery",
            "phase5",
            "phase6",
            "package",
            "validation",
        )
        if (value := getattr(options, key))
    }
    options = options.model_copy(update=updates)
    prior_dirs = [
        Path(updates[key])
        for key in ("discovery", "phase5", "phase6", "package")
        if key in updates
    ]
    if options.validation:
        prior_dirs.append(Path(options.validation).parent)
    if any(output.is_relative_to(path) for path in prior_dirs):
        raise ValueError("Run output must be outside reused artifact directories")
    # A dedicated run directory and SQLite database separate every candidate generation invocation.
    run_id = uuid4().hex
    directory = output / run_id
    database = (
        checkpoint.resolve()
        if checkpoint is not None
        else directory / "checkpoints.sqlite"
    )
    if database.is_relative_to(manager.repo) or database.is_relative_to(
        manager.root / ".git"
    ):
        raise ValueError(
            "Checkpoint must be outside the pinned checkout and Git metadata"
        )
    if any(database.is_relative_to(path) for path in prior_dirs):
        raise ValueError("Checkpoint must be outside reused artifact directories")
    directory.mkdir(parents=True)
    database.parent.mkdir(parents=True, exist_ok=True)
    identity = RunIdentity(
        run_id=run_id, root=str(manager.root), checkpoint=str(database), options=options
    )
    (directory / ".artifact-layout-v2").touch(exist_ok=False)
    write_json(directory / "run.json", identity.model_dump())
    return directory


def locate_run(output: Path, run_id: str) -> Path:
    if not re.fullmatch(r"[a-f0-9]{32}", run_id):
        raise ValueError("Invalid factory run ID")
    directory = output.resolve() / run_id
    if not (directory / "run.json").is_file():
        raise ValueError(f"Factory run does not exist: {run_id}")
    return directory


def load_identity(directory: Path) -> RunIdentity:
    try:
        identity = RunIdentity.model_validate_json(
            (directory / "run.json").read_bytes()
        )
    except (OSError, ValidationError) as error:
        raise ValueError("Missing or incompatible factory run metadata") from error
    if directory.name != identity.run_id:
        raise ValueError("Factory run directory does not match its recorded identity")
    return identity


def _state(state: dict, identity: RunIdentity) -> FactoryState:
    try:
        valid = TypeAdapter(FactoryState).validate_python(state, strict=True)
    except ValidationError as error:
        raise ValueError("Invalid factory checkpoint state") from error
    if (
        valid.get("schema_version") != identity.schema_version
        or valid.get("run_id") != identity.run_id
        or RunOptions.model_validate(valid.get("options")) != identity.options
        or "started_at" not in valid
    ):
        raise ValueError(
            "Factory checkpoint schema, identity or budgets are incompatible"
        )
    return valid


def _report(
    directory: Path,
    identity: RunIdentity,
    state: FactoryState,
    journal: Journal,
    override: str | None = None,
    reason: str | None = None,
) -> dict:
    accepted = state.get("accepted", [])
    stages = journal.stages()
    metrics = journal.metrics()
    result = {
        **state,
        "status": override or state.get("status", "running"),
        "stop_reason": reason or state.get("stop_reason"),
        "requested_tasks": identity.options.target,
        "accepted_count": len(accepted),
        "reused_tasks": sum(item["reused"] for item in accepted),
        "new_tasks": sum(not item["reused"] for item in accepted),
        "rejected_count": len(state.get("rejected", [])),
        "accepted_domains": sorted({item["domain"] for item in accepted}),
        "checkpoint": identity.checkpoint,
        "run_directory": str(directory),
        "stages": stages,
        **metrics,
        "elapsed_seconds": round(
            state.get("finished_at", time.time()) - state["started_at"], 3
        ),
        "limitations": [
            "A process crash before a receipt may replay an unfinished operation; reserved API attempts still count.",
            "Baseline or downstream semantic failures are rejected after service-owned repairs.",
        ],
    }
    write_json(directory / "run_summary.json", result)
    rows = [
        f"# Factory run {identity.run_id}",
        "",
        f"Status: {result['status']}. Accepted {result['accepted_count']} of {result['requested_tasks']}.",
        f"New tasks: {result['new_tasks']}. Reused tasks: {result['reused_tasks']}.",
        f"Model API attempts: {result['model_calls']}.",
        f"Stop reason: {result['stop_reason']}.",
        "",
    ]
    rows.extend(f"- {item['title']} — {item['validation']}" for item in accepted)
    (directory / "summary.md").write_text("\n".join(rows) + "\n", encoding="utf-8")
    return result


def run_factory(directory: Path, *, resume: bool = False, services=None) -> dict:
    identity = load_identity(directory)
    if resume and not Path(identity.checkpoint).is_file():
        raise ValueError("Missing SQLite checkpoint for this factory run")
    manager = RepositoryManager(Path(identity.root))
    with (
        _locked(directory),
        closing(sqlite3.connect(identity.checkpoint, check_same_thread=False)) as db,
        closing(
            sqlite3.connect(identity.checkpoint, check_same_thread=False)
        ) as journal_db,
    ):
        try:
            journal = Journal(
                journal_db,
                identity.run_id,
                identity.options.model_budget,
                limits=identity.options,
                raw_output=(
                    directory / "private-model-output"
                    if os.environ.get("TASK_FACTORY_CAPTURE_MODEL_OUTPUT") == "1"
                    else None
                ),
            )
            workflow = FactoryWorkflow(
                identity,
                services or FactoryServices(manager, directory, identity.options),
                journal,
            )
            graph = compile_workflow(workflow, SqliteSaver(db))
            config = _config(identity)
            snapshot = graph.get_state(config)
            if snapshot.values:
                saved = _state(snapshot.values, identity)
                if not resume:
                    raise ValueError(
                        "Factory run already has a checkpoint. Use resume."
                    )
                journal.verify_receipts()
                if (
                    saved.get("base_commit")
                    and manager.require_baseline().base_commit != saved["base_commit"]
                ):
                    raise ValueError(
                        "Checkpoint base commit differs from factory configuration"
                    )
                if not snapshot.next:
                    return _report(directory, identity, saved, journal)
                inputs = None
            else:
                if resume:
                    raise ValueError("No checkpoint thread was found for this run")
                inputs = {
                    "schema_version": 1,
                    "run_id": identity.run_id,
                    "options": identity.options.model_dump(),
                    "started_at": time.time(),
                }
            try:
                with tracing_context(enabled=False):
                    for _ in graph.stream(
                        inputs, config, stream_mode="updates", durability="sync"
                    ):
                        pass
            except (KeyboardInterrupt, GraphRecursionError) as error:
                saved = _state(graph.get_state(config).values, identity)
                stopped = (
                    "interrupted"
                    if isinstance(error, KeyboardInterrupt)
                    else "recursion_limit"
                )
                return _report(
                    directory,
                    identity,
                    saved,
                    journal,
                    "interrupted" if stopped == "interrupted" else "partial",
                    stopped,
                )
            saved = _state(graph.get_state(config).values, identity)
            return _report(directory, identity, saved, journal)
        except sqlite3.DatabaseError as error:
            raise ValueError(
                "Cannot read or write factory SQLite checkpoint"
            ) from error


def run_status(directory: Path) -> dict:
    identity = load_identity(directory)
    database = Path(identity.checkpoint)
    if not database.is_file():
        return {
            "run_id": identity.run_id,
            "status": "initialized",
            "checkpoint": str(database),
        }
    with closing(sqlite3.connect(database, check_same_thread=False)) as db:
        try:
            journal = Journal(db, identity.run_id, identity.options.model_budget)
            workflow = FactoryWorkflow(
                identity,
                FactoryServices(
                    RepositoryManager(Path(identity.root)), directory, identity.options
                ),
                journal,
            )
            saved = compile_workflow(workflow, SqliteSaver(db)).get_state(
                _config(identity)
            )
            if not saved.values:
                return {"run_id": identity.run_id, "status": "initialized"}
            current = _state(saved.values, identity)
            summary = directory / "run_summary.json"
            final = read_json(summary) if summary.is_file() else {}
            return {
                "run_id": identity.run_id,
                "status": final.get("status", current.get("status")),
                "stage": current.get("stage"),
                "pending_nodes": list(saved.next),
                "accepted_count": len(current.get("accepted", [])),
                "stop_reason": final.get("stop_reason", current.get("stop_reason")),
                "checkpoint": str(database),
                "summary": str(summary) if summary.is_file() else None,
                **journal.metrics(),
            }
        except sqlite3.DatabaseError as error:
            raise ValueError("Cannot read factory SQLite checkpoint") from error
