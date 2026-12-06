"""Durable operation receipts and API-attempt reservations for a factory thread."""

import json
import os
import sqlite3
import time
from pathlib import Path

from task_factory.execution_budget import RunStop
from task_factory.factory_state import RunOptions
from task_factory.llm import ModelSettings
from task_factory.solution_artifacts import checksum


def artifact_hash(path: Path) -> str:
    if path.is_symlink():
        raise ValueError(f"Unsafe artifact symlink: {path}")
    if path.is_file():
        return checksum(path.read_bytes())
    if not path.is_dir():
        raise ValueError(f"Missing artifact: {path}")
    inventory = {
        item.relative_to(path).as_posix(): artifact_hash(item)
        for item in sorted(path.rglob("*"))
        if item.is_file() or item.is_symlink()
    }
    return checksum(json.dumps(inventory, sort_keys=True).encode())


class Journal:
    def __init__(
        self,
        db: sqlite3.Connection,
        run_id: str,
        model_budget: int,
        *,
        raw_output: Path | None = None,
        limits: RunOptions | None = None,
    ) -> None:
        self.db = db
        self.run_id = run_id
        self.model_budget = model_budget
        self.model_reserve = 0
        self.current_call: int | None = None
        self.operation = ""
        self.raw_output = raw_output
        self.limits = limits
        self.candidate: str | None = None
        with db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS factory_operations (run TEXT, op TEXT, stage TEXT, "
                "started REAL, duration REAL, updates TEXT, refs TEXT, reused INTEGER, "
                "PRIMARY KEY(run, op))"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS factory_calls (id INTEGER PRIMARY KEY, run TEXT, "
                "op TEXT, provider TEXT, model TEXT, purpose TEXT, attempt INTEGER, "
                "started REAL, outcome TEXT, usage TEXT)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS factory_call_details (id INTEGER PRIMARY KEY, "
                "reasoning_effort TEXT, latency_seconds REAL, estimated_usd REAL)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS factory_call_scopes "
                "(id INTEGER PRIMARY KEY, candidate TEXT)"
            )

    def check_limits(self) -> None:
        if (limits := self.limits) is None:
            return
        if (
            limits.stage_model_budget is not None
            and self.db.execute(
                "SELECT count(*) FROM factory_calls WHERE run=? AND op=?",
                (self.run_id, self.operation),
            ).fetchone()[0]
            >= limits.stage_model_budget
        ):
            raise RunStop("stage_model_budget_exhausted")
        if (
            self.candidate
            and limits.candidate_model_budget is not None
            and self.db.execute(
                "SELECT count(*) FROM factory_calls JOIN factory_call_scopes USING(id) "
                "WHERE run=? AND candidate=?",
                (self.run_id, self.candidate),
            ).fetchone()[0]
            >= limits.candidate_model_budget
        ):
            raise RunStop("candidate_model_budget_exhausted")
        if limits.reported_token_budget is not None:
            usage = self.db.execute(
                "SELECT usage FROM factory_calls WHERE run=?", (self.run_id,)
            )
            if (
                sum(json.loads(row[0] or "{}").get("total_tokens", 0) for row in usage)
                >= limits.reported_token_budget
            ):
                raise RunStop("reported_token_budget_exhausted")
        if (
            limits.reported_cost_budget is not None
            and self.db.execute(
                "SELECT coalesce(sum(estimated_usd), 0) FROM factory_calls "
                "JOIN factory_call_details USING(id) WHERE run=?",
                (self.run_id,),
            ).fetchone()[0]
            >= limits.reported_cost_budget
        ):
            raise RunStop("reported_cost_budget_exhausted")

    def record_details(
        self,
        settings: ModelSettings,
        elapsed: float,
        usage: dict[str, int],
        content: object,
    ) -> None:
        cost = None
        cached = usage.get("cached_tokens", 0)
        if (
            settings.input_usd_per_million is not None
            and settings.output_usd_per_million is not None
            and "prompt_tokens" in usage
            and "completion_tokens" in usage
            and (not cached or settings.cached_input_usd_per_million is not None)
        ):
            cost = (
                max(0, usage["prompt_tokens"] - cached) * settings.input_usd_per_million
                + cached * (settings.cached_input_usd_per_million or 0)
                + usage["completion_tokens"] * settings.output_usd_per_million
            ) / 1_000_000
        with self.db:
            self.db.execute(
                "INSERT INTO factory_call_details VALUES (?, ?, ?, ?)",
                (self.current_call, settings.reasoning_effort, round(elapsed, 3), cost),
            )
        if self.raw_output is not None and isinstance(content, str):
            self.raw_output.mkdir(mode=0o700, exist_ok=True)
            if self.raw_output.is_symlink() or self.raw_output.stat().st_mode & 0o077:
                raise ValueError("Raw model output directory is not private")
            path = self.raw_output / f"{self.current_call}.txt"
            with os.fdopen(
                os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600),
                "w",
                encoding="utf-8",
            ) as stream:
                stream.write(content)

    def receipt(self, operation: str) -> dict | None:
        row = self.db.execute(
            "SELECT updates, refs FROM factory_operations WHERE run = ? AND op = ?",
            (self.run_id, operation),
        ).fetchone()
        if row is None:
            return None
        for path, digest in json.loads(row[1]).items():
            if artifact_hash(Path(path)) != digest:
                raise ValueError(f"Completed operation artifact changed: {path}")
        return json.loads(row[0])

    def save(
        self, stage: str, started: float, updates: dict, paths: list[str], reused: bool
    ) -> None:
        refs = {path: artifact_hash(Path(path)) for path in paths}
        with self.db:
            self.db.execute(
                "INSERT INTO factory_operations VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    self.run_id,
                    self.operation,
                    stage,
                    started,
                    round(time.time() - started, 3),
                    json.dumps(updates),
                    json.dumps(refs),
                    int(reused),
                ),
            )

    def verify_receipts(self) -> None:
        for (operation,) in self.db.execute(
            "SELECT op FROM factory_operations WHERE run = ?", (self.run_id,)
        ):
            self.receipt(operation)

    def remaining_calls(self) -> int:
        count = self.db.execute(
            "SELECT count(*) FROM factory_calls WHERE run = ?", (self.run_id,)
        ).fetchone()[0]
        return self.model_budget - count

    def start(self, provider: str, model: str, operation: str, attempt: int) -> None:
        with self.db:
            remaining = self.remaining_calls()
            if remaining <= 0:
                raise RunStop("model_call_budget_exhausted")
            if remaining <= self.model_reserve:
                raise RunStop("downstream_model_budget_reserved")
            self.check_limits()
            self.current_call = self.db.execute(
                "INSERT INTO factory_calls (run,op,provider,model,purpose,attempt,started) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    self.run_id,
                    self.operation,
                    provider,
                    model,
                    operation,
                    attempt,
                    time.time(),
                ),
            ).lastrowid
            self.db.execute(
                "INSERT INTO factory_call_scopes VALUES (?, ?)",
                (self.current_call, self.candidate),
            )

    def finish(self, outcome: str, usage: dict[str, int]) -> None:
        with self.db:
            self.db.execute(
                "UPDATE factory_calls SET outcome=?,usage=? WHERE id=?",
                (outcome, json.dumps(usage), self.current_call),
            )
        if outcome in {"http_401", "http_403", "quota_exhausted"}:
            raise RunStop(
                {
                    "http_401": "invalid_model_credentials",
                    "http_403": "model_access_denied",
                    "quota_exhausted": "model_quota_exhausted",
                }[outcome]
            )

    def metrics(self) -> dict:
        rows = self.db.execute(
            "SELECT provider,model,attempt,outcome,usage FROM factory_calls WHERE run=? ORDER BY id",
            (self.run_id,),
        ).fetchall()
        tokens: dict[str, int] = {}
        for _, _, _, _, usage in rows:
            for key, value in json.loads(usage or "{}").items():
                tokens[key] = tokens.get(key, 0) + value
        return {
            "model_calls": len(rows),
            "token_usage": tokens,
            "model_retries": sum(row[2] > 1 for row in rows),
            "models": sorted({f"{row[0]}/{row[1]}" for row in rows}),
            "model_outcomes": [row[3] for row in rows],
            "model_call_details": [
                {
                    "operation": purpose,
                    "stage_receipt": operation,
                    "provider": provider,
                    "deployment": deployment,
                    "candidate": candidate,
                    "attempt": attempt,
                    "outcome": outcome,
                    "token_usage": json.loads(usage or "{}"),
                    "reasoning_effort": effort,
                    "latency_seconds": duration,
                    "estimated_usd": cost,
                }
                for purpose, operation, provider, deployment, candidate, attempt, outcome, usage, effort, duration, cost in self.db.execute(
                    "SELECT purpose, op, provider, model, candidate, attempt, outcome, usage, "
                    "reasoning_effort, latency_seconds, estimated_usd "
                    "FROM factory_calls LEFT JOIN factory_call_details USING(id) "
                    "LEFT JOIN factory_call_scopes USING(id) "
                    "WHERE run=? ORDER BY id",
                    (self.run_id,),
                )
            ],
        }

    def stages(self) -> list[dict]:
        records = []
        for op, stage, start, duration, refs, reused, raw in self.db.execute(
            "SELECT op,stage,started,duration,refs,reused,updates FROM factory_operations "
            "WHERE run=? ORDER BY rowid",
            (self.run_id,),
        ):
            updates = json.loads(raw)
            records.append(
                {
                    "operation": op,
                    "stage": stage,
                    "started_at": start,
                    "seconds": duration,
                    "status": "failed"
                    if updates.get("failure")
                    else "reused"
                    if reused
                    else "completed",
                    "reused": bool(reused),
                    "artifacts": json.loads(refs),
                    "model_calls": updates.get("model_calls", 0),
                    "progress": {
                        key: updates[key]
                        for key in (
                            "base_commit",
                            "upstream_revision",
                            "generated",
                            "reviewed",
                            "current",
                            "retries",
                            "stop_reason",
                            "failure",
                        )
                        if key in updates
                    },
                }
            )
        return records
