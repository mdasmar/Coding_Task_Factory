"""Sequential LangGraph orchestration and explicit failure routing."""

import re
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

from langgraph.graph import END, START, StateGraph
from pydantic import ValidationError

from task_factory.execution_budget import DEADLINE, RunStop, bounded_timeout
from task_factory.factory_journal import Journal
from task_factory.factory_services import FactoryServices, read_json
from task_factory.factory_state import CandidateRef, FactoryState, RunIdentity
from task_factory.llm import (
    MODEL_ATTEMPTS,
    ModelError,
    ModelProviderError,
    ModelTransportError,
    StructuredOutputError,
)
from task_factory.quality import overlap

Updates = tuple[dict, list[str], bool]
Node = Callable[[FactoryState], Updates]


def failure(
    stage: str,
    category: str,
    detail: str,
    *,
    retryable: bool = False,
    fatal: bool = False,
) -> dict:
    return {
        "failure": dict(
            stage=stage,
            category=category,
            detail=detail,
            retryable=retryable,
            fatal=fatal,
        )
    }


class FactoryWorkflow:
    def __init__(
        self, identity: RunIdentity, services: FactoryServices, journal: Journal
    ) -> None:
        self.identity = identity
        self.options = identity.options
        self.services = services
        self.journal = journal

    def wrap(self, stage: str, node: Node):
        def run(state: FactoryState) -> dict:
            operation = f"{stage}:{len(state.get('discovery_outputs', []))}:{state.get('rounds', 0)}:{state.get('considered', 0)}:{state.get('infra_retries', 0)}"
            if state.get("recovery_pass"):
                operation += ":recovered"
            self.journal.operation = operation
            current = state.get("current")
            self.journal.candidate = current["key"] if current else None
            self.journal.current_call = None
            previous = self.journal.receipt(operation)
            if previous is not None:
                return previous
            started = time.time()
            remaining = self.options.overall_timeout - (started - state["started_at"])
            reason = (
                "overall_duration_exhausted"
                if remaining <= self.options.stage_timeout
                else "stage_timeout"
            )
            limit = min(remaining, self.options.stage_timeout)
            observer = MODEL_ATTEMPTS.set(self.journal)
            deadline = DEADLINE.set((time.monotonic() + limit, reason))
            try:
                if stage not in {
                    "handle_failure",
                    "reject_candidate",
                    "check_completion",
                    "finalize_report",
                }:
                    bounded_timeout(1)
                print(f"[{self.identity.run_id[:8]}] {stage}", file=sys.stderr)
                updates, paths, reused = node(state)
                if stage not in {
                    "handle_failure",
                    "reject_candidate",
                    "check_completion",
                    "finalize_report",
                }:
                    bounded_timeout(1)
            except RunStop as error:
                updates, paths, reused = (
                    failure(
                        stage,
                        error.reason,
                        error.reason,
                        fatal=error.reason
                        not in {
                            "stage_model_budget_exhausted",
                            "candidate_model_budget_exhausted",
                        },
                    ),
                    [],
                    False,
                )
            except (
                OSError,
                ValueError,
                KeyError,
                ModelError,
                subprocess.SubprocessError,
            ) as error:
                fatal = stage in {
                    "initialize_repository",
                    "analyze_repository",
                    "discover_candidates",
                    "initialize_run",
                }
                if isinstance(error, ModelProviderError):
                    category = error.category
                    fatal = True
                elif isinstance(error, ModelTransportError):
                    category = error.category
                    fatal = True
                elif isinstance(error, StructuredOutputError):
                    category = "structured_output_failure"
                elif isinstance(error, ModelError):
                    category = "model_execution_failure"
                elif isinstance(error, (OSError, subprocess.SubprocessError)):
                    category = "environment_failure"
                else:
                    category = (
                        "invalid_artifacts"
                        if stage != "package_harbor_task"
                        else "package_integrity"
                    )
                if stage == "discover_candidates":
                    updates = {"rounds": state.get("rounds", 0) + 1}
                else:
                    updates = {}
                detail = (
                    "Artifact data did not match its schema"
                    if isinstance(error, ValidationError)
                    else str(error)
                )
                updates.update(failure(stage, category, detail, fatal=fatal))
                paths, reused = [], False
            finally:
                DEADLINE.reset(deadline)
                MODEL_ATTEMPTS.reset(observer)
            metrics = self.journal.metrics()
            if (
                self.journal.current_call is not None
                and updates.get("failure")
                and metrics["model_outcomes"][-1:] == ["http_429"]
            ):
                if updates["failure"]["category"] not in {
                    "model_call_budget_exhausted",
                    "downstream_model_budget_reserved",
                    "insufficient_model_budget_for_discovery_and_candidate",
                    "insufficient_model_budget_for_candidate",
                    "overall_duration_exhausted",
                    "stage_timeout",
                }:
                    updates.update(
                        failure(
                            stage,
                            "model_rate_limit_exhausted",
                            "Provider retries were exhausted",
                            fatal=True,
                        )
                    )
            updates.update(
                stage=stage,
                model_calls=metrics["model_calls"],
                token_usage=metrics["token_usage"],
            )
            self.journal.save(stage, started, updates, paths, reused)
            label = (
                "failed"
                if updates.get("failure")
                else "reused"
                if reused
                else "completed"
            )
            if problem := updates.get("failure"):
                current = state.get("current") or {}
                detail = " ".join(problem["detail"].split())
                detail = re.sub(
                    r"(?i)(bearer |api[_ -]?key[=: ]+)[^ ,;]+", r"\1[redacted]", detail
                )
                phase5 = updates.get("phase5") or state.get("phase5")
                report = (
                    str(Path(phase5) / "baseline_report.json")
                    if phase5
                    else (paths[0] if paths else "unavailable")
                )
                round_no = state.get("rounds", 0)
                discovery = state.get("discovery_outputs", [])
                if current.get("discovery") in discovery:
                    round_no = discovery.index(current["discovery"]) + 1
                retries = updates.get("retries", state.get("retries", {}))
                print(
                    f"[{self.identity.run_id[:8]}] round={round_no} "
                    f"{current.get('candidate_id', '-')} {current.get('title', '')} "
                    f"{stage} failed ({problem['category']}): {detail[:600]} "
                    f"| retries={retries} | model remaining={max(0, self.options.model_budget - metrics['model_calls'])} "
                    f"| report={report}",
                    file=sys.stderr,
                )
            else:
                print(f"[{self.identity.run_id[:8]}] {stage} {label}", file=sys.stderr)
            return updates

        return run

    def initialize_run(self, state: FactoryState) -> Updates:
        return (
            dict(
                pool=[],
                accepted=[],
                rejected=[],
                domains=[],
                fingerprints=[],
                discovery_outputs=[],
                rounds=0,
                generated=0,
                reused_candidates=0,
                considered=0,
                reviewed=0,
                infra_retries=0,
                retries={},
                failure_classes=[],
                failure=None,
                status="running",
            ),
            [],
            False,
        )

    def initialize_repository(self, state: FactoryState) -> Updates:
        url, commit = self.services.initialize()
        return {"repository_url": url, "base_commit": commit}, [], False

    def analyze_repository(self, state: FactoryState) -> Updates:
        path, reused = self.services.analysis(state["base_commit"])
        return {"analysis": str(path)}, [str(path)], reused

    def discover_candidates(self, state: FactoryState) -> Updates:
        reuse = self.options.discovery and not state["discovery_outputs"]
        if reuse:
            path = Path(self.options.discovery)
            round_no = state["rounds"]
        else:
            round_no = state["rounds"] + 1
            count = min(
                self.options.pool_size,
                self.options.candidate_budget
                - max(state["generated"], state["considered"]),
            )
            if self.journal.remaining_calls() < (
                self.services.discovery_calls_required(round_no, count) + 4
            ):
                raise RunStop("insufficient_model_budget_for_discovery_and_candidate")
            self.journal.model_reserve = 5
            try:
                path = self.services.discover(
                    state["base_commit"],
                    count,
                    state.get("upstream_revision", ""),
                    state["discovery_outputs"],
                    round_no,
                    {item["key"] for item in state["accepted"]},
                )
            finally:
                self.journal.model_reserve = 0
        proposals, reviews = (
            self.services.read_pool(
                path, state["base_commit"], state.get("upstream_revision", "")
            )
            if not reuse
            else self.services.read_discovery(
                path, state["base_commit"], state.get("upstream_revision", "")
            )
        )
        if not reuse and (path / "pool.json").is_file():
            pool = [
                self.services.candidate_ref(
                    item, self.services.review_path(path, item.candidate_id)
                )
                | {"proposal_pool": str(path)}
                for item in proposals
            ]
        else:
            pool = [self.services.candidate_ref(item, path) for item in proposals]
        if reuse and self.options.phase5:
            picked = read_json(Path(self.options.phase5) / "baseline_report.json")[
                "candidate_id"
            ]
            if picked not in {ref["candidate_id"] for ref in pool}:
                raise ValueError("Reused candidate is missing from discovery")
            pool.sort(key=lambda ref: ref["candidate_id"] != picked)
            if self.options.reuse_only:
                pool = [ref for ref in pool if ref["candidate_id"] == picked]
        return (
            {
                "pool": pool,
                "discovery_outputs": [*state["discovery_outputs"], str(path)],
                "upstream_revision": read_json(path / "upstream.json")["revision"],
                "rounds": round_no,
                "generated": state["generated"] + (0 if reuse else len(proposals)),
                "reused_candidates": state["reused_candidates"]
                + (len(proposals) if reuse else 0),
                "reviewed": state["reviewed"] + len(reviews),
                "failure": None,
            },
            [str(path)],
            bool(reuse),
        )

    def select_candidate(self, state: FactoryState) -> Updates:
        ref, *remaining = state["pool"]
        return (
            {
                "current": ref,
                "pool": remaining,
                "considered": state["considered"] + 1,
                "phase5": None,
                "specification": None,
                "phase6": None,
                "package": None,
                "validation": None,
                "infra_retries": 0,
                "recovery_pass": 0,
                "failure": None,
                "domains": sorted({*state["domains"], ref["domain"]}),
            },
            [],
            False,
        )

    def review_candidate(self, state: FactoryState) -> Updates:
        current = self.current(state)
        if current["fingerprint"] in state["fingerprints"]:
            return (
                failure(
                    "review_candidate",
                    "duplicate_feature",
                    "An equivalent behavior was already approved",
                ),
                [],
                False,
            )
        paths = []
        updates = {}
        if pool := current.get("proposal_pool"):
            if (
                not (Path(current["discovery"]) / "reviews.json").is_file()
                and self.journal.remaining_calls() < 5
            ):
                raise RunStop("insufficient_model_budget_for_discovery_and_candidate")
            self.journal.model_reserve = 4
            try:
                path = self.services.review_pending(
                    Path(pool),
                    current["candidate_id"],
                    state["base_commit"],
                    state["upstream_revision"],
                    [
                        (item["discovery"], item["candidate_id"])
                        for item in state["accepted"]
                    ],
                    resolve_gaps=self.journal.remaining_calls() >= 6,
                )
            finally:
                self.journal.model_reserve = 0
            paths = [str(path)]
            updates = {"reviewed": state["reviewed"] + 1}
        _, reviews = self.services.read_discovery(
            Path(current["discovery"]), state["base_commit"], state["upstream_revision"]
        )
        decision = next(
            item for item in reviews if item.candidate_id == current["candidate_id"]
        )
        if not decision.accepted:
            reasons = "; ".join(decision.rejection_reasons)
            kind = (
                "review_model_failure"
                if "Reviewer " in reasons
                else "duplicate_feature"
                if any(
                    word in reasons.casefold()
                    for word in ("duplicate", "semantically equivalent")
                )
                else "novelty_equivalent"
                if any(
                    reason.endswith("equivalence: found")
                    for reason in decision.rejection_reasons
                )
                else "novelty_unsuitable"
                if getattr(decision, "assessment", None) is not None
                and (
                    not decision.assessment.deterministic
                    or decision.assessment.bug_fix
                    or not decision.assessment.safe_and_local
                )
                else "novelty_evidence_insufficient"
                if "uncertain" in reasons or "could not be confirmed" in reasons
                else "novelty_rejected"
            )
            return updates | failure("review_candidate", kind, reasons), paths, False
        self.services.approved(current, state["base_commit"])
        return updates, paths, not paths

    @staticmethod
    def current(state: FactoryState) -> CandidateRef:
        current = state.get("current")
        if current is None:
            raise ValueError("No selected candidate")
        return current

    def reuse(self, state: FactoryState, path: str | None) -> bool:
        return bool(
            path
            and self.options.discovery
            and self.options.phase5
            and Path(self.current(state)["discovery"]) == Path(self.options.discovery)
            and read_json(Path(self.options.phase5) / "baseline_report.json")[
                "candidate_id"
            ]
            == self.current(state)["candidate_id"]
        )

    def phase5(self, state: FactoryState) -> Updates:
        reused = (
            not (self.options.regenerate_tests or self.options.legacy_probe)
            and self.reuse(state, self.options.phase5)
            and read_json(Path(self.options.phase5) / "baseline_report.json").get(
                "passed"
            )
            is True
        )
        if reused:
            path = Path(self.options.phase5)
        else:
            # Recovery can supply one or more Phase 5 artifacts. Fresh candidates
            # need requirements, tests, review, and then a reference solution.
            minimum = 2 if self.reuse(state, self.options.phase5) else 4
            if self.journal.remaining_calls() < minimum:
                raise RunStop("insufficient_model_budget_for_candidate")
            self.journal.model_reserve = 1
            try:
                path = self.services.phase5(self.current(state), state["base_commit"])
            finally:
                self.journal.model_reserve = 0
        quality = path / "test_quality_review.json"
        validation = read_json(path / "baseline_report.json")
        repairs = (
            max(0, len(read_json(quality).get("attempts", [])) - 1)
            if quality.is_file() and not reused and not validation.get("quality_reused")
            else 0
        )
        instruction = path / "instruction.md"
        failure_updates = {}
        if validation.get("passed") is not True:
            failure_updates, _, _ = self.verify_baseline({**state, "phase5": str(path)})
        return (
            {
                **failure_updates,
                "phase5": str(path),
                "specification": str(instruction) if instruction.is_file() else None,
                "retries": {
                    **state["retries"],
                    "test_quality": state["retries"].get("test_quality", 0) + repairs,
                },
            },
            [str(path)],
            reused,
        )

    def verify_baseline(self, state: FactoryState) -> Updates:
        report = read_json(Path(state["phase5"]) / "baseline_report.json")
        if (
            report.get("base_commit") != state["base_commit"]
            or report.get("candidate_id") != self.current(state)["candidate_id"]
        ):
            raise ValueError("Phase 5 report identity disagrees")
        if not report.get("passed"):
            details = report.get("error") or "; ".join(report.get("errors", []))
            if reported_stage := report.get("stage"):
                details = f"{reported_stage}: {details}"
            category = report.get("failure_category")
            if category in {
                "model_timeout",
                "model_transport_failure",
                "environment_failure",
                "model_quota_exhausted",
                "invalid_model_credentials",
                "structured_output_failure",
            }:
                return (
                    failure(
                        "verify_baseline",
                        category,
                        details,
                        fatal=category != "structured_output_failure",
                    ),
                    [],
                    False,
                )
            kind = (
                "test_quality_failure"
                if report.get("stage") == "test quality"
                else "baseline_failure"
            )
            if "No feature test showed" in details:
                kind = "baseline_feature_not_demonstrated"
            if "Feature collection" in details:
                kind = "test_collection_failure"
            return failure("verify_baseline", kind, details), [], False
        return {}, [], state["phase5"] == self.options.phase5

    def phase6(self, state: FactoryState) -> Updates:
        reused = self.reuse(state, self.options.phase6)
        path = (
            Path(self.options.phase6)
            if reused
            else self.services.phase6(
                self.current(state), Path(state["phase5"]), state["base_commit"]
            )
        )
        repairs = (
            0
            if reused
            else read_json(path / "solution_report.json").get("repair_count", 0)
        )
        return (
            {
                "phase6": str(path),
                "retries": {
                    **state["retries"],
                    "solution": state["retries"].get("solution", 0) + repairs,
                },
            },
            [str(path)],
            reused,
        )

    def verify_solution(self, state: FactoryState) -> Updates:
        report = read_json(Path(state["phase6"]) / "solution_report.json")
        if (
            report.get("base_commit") != state["base_commit"]
            or report.get("candidate_id") != self.current(state)["candidate_id"]
        ):
            raise ValueError("Phase 6 report identity disagrees")
        if not report.get("passed") or not (report.get("final_verification") or {}).get(
            "passed"
        ):
            attempts = report.get("attempts", [])
            latest = attempts[-1].get("verification", {}) if attempts else {}
            category = (latest.get("categories") or ["solution_failure"])[0]
            return (
                failure(
                    "verify_reference_solution",
                    category,
                    "Phase 6 verification did not pass",
                ),
                [],
                False,
            )
        return {}, [], self.reuse(state, self.options.phase6)

    def diagnose_test_failure(self, state: FactoryState) -> Updates:
        if self.journal.remaining_calls() < 3:
            return (
                failure(
                    "diagnose_test_failure",
                    "insufficient_model_budget_for_candidate",
                    "Test repair, semantic review and solution verification need three calls",
                    fatal=True,
                ),
                [],
                False,
            )
        self.journal.model_reserve = 1
        try:
            path = self.services.diagnose(
                self.current(state),
                Path(state["phase5"]),
                Path(state["phase6"]),
                state["base_commit"],
            )
        finally:
            self.journal.model_reserve = 0
        if path is None:
            return (
                failure(
                    "diagnose_test_failure",
                    "inconclusive_diagnosis",
                    "No independently executable, unambiguous legacy projection",
                ),
                [],
                False,
            )
        updates, _, _ = self.verify_baseline({**state, "phase5": str(path)})
        return (
            {
                "recovery_pass": 1,
                "phase5": str(path),
                "phase6": None,
                "specification": str(path / "instruction.md"),
                "failure": None,
                **updates,
            },
            [str(path)],
            False,
        )

    def package(self, state: FactoryState) -> Updates:
        reused = self.reuse(state, self.options.package)
        phase5, phase6 = Path(state["phase5"]), Path(state["phase6"])
        package = (
            Path(self.options.package)
            if reused
            else self.services.package(self.current(state), phase5, phase6)
        )
        self.services.check_chain(package, phase5, phase6)
        return (
            {"package": str(package)},
            [str(package), str(package.parent / (package.name + ".packaging.json"))],
            reused,
        )

    def validate(self, state: FactoryState) -> Updates:
        reused = self.reuse(state, self.options.validation)
        package = Path(state["package"])
        report = (
            Path(self.options.validation)
            if reused
            else self.services.validate(
                self.current(state), package, state["infra_retries"]
            )
        )
        payload = read_json(report)
        for mode in ("nop", "oracle"):
            trial = payload.get(mode)
            if trial and "reward" in trial:
                print(
                    f"{mode.upper()} {trial.get('status', 'recorded')}, reward {trial['reward']}. {report}",
                    file=sys.stderr,
                )
        updates = {"validation": str(report), "failure": None}
        if not payload.get("accepted"):
            labels = payload.get("failures", [])
            exceptions = [
                (payload.get(agent) or {}).get("exception") or {}
                for agent in ("nop", "oracle")
            ]
            transient = any(
                item.get("exception_type")
                in {
                    "ConnectionResetError",
                    "ConnectionError",
                    "DockerDaemonUnavailable",
                }
                for item in exceptions
            )
            updates.update(
                failure(
                    "validate_with_harbor",
                    (labels or ["harbor_rejected"])[0],
                    ", ".join(labels) or "Harbor rejected the task",
                    retryable=transient and not reused,
                )
            )
        return updates, [str(report.parent)], reused

    def handle_failure(self, state: FactoryState) -> Updates:
        problem = state["failure"]
        categories = sorted({*state.get("failure_classes", []), problem["category"]})
        if problem["fatal"] or not state.get("current"):
            return (
                {"stop_reason": problem["category"], "failure_classes": categories},
                [],
                False,
            )
        if (
            problem["retryable"]
            and state["retries"].get("infrastructure", 0)
            < self.options.infrastructure_retries
        ):
            return (
                {
                    "failure": None,
                    "infra_retries": state["infra_retries"] + 1,
                    "failure_classes": categories,
                    "retries": {
                        **state["retries"],
                        "infrastructure": state["retries"].get("infrastructure", 0) + 1,
                    },
                },
                [],
                False,
            )
        return {"failure_classes": categories}, [], False

    def accept(self, state: FactoryState) -> Updates:
        current = self.current(state)
        approved = self.services.approved(current, state["base_commit"])
        if approved is not None:
            candidate, _ = approved
            for prior in state["accepted"]:
                previous = self.services.approved(prior, state["base_commit"])
                if previous is not None and overlap(candidate, previous[0]):
                    return (
                        failure(
                            "accept_candidate",
                            "duplicate_feature",
                            "Final behavioral overlap screen rejected candidate",
                        ),
                        [],
                        False,
                    )
        verified = self.services.acceptance(
            Path(state["package"]),
            Path(state["phase5"]),
            Path(state["phase6"]),
            Path(state["validation"]),
        )
        if any(item["key"] == current["key"] for item in state["accepted"]):
            return {"current": None}, [], False
        reused = self.reuse(state, self.options.validation)
        item = {
            **current,
            **verified,
            "package": state["package"],
            "validation": state["validation"],
            "reused": reused,
        }
        return (
            {
                "accepted": [*state["accepted"], item],
                "current": None,
                "fingerprints": [*state["fingerprints"], current["fingerprint"]],
            },
            [],
            reused,
        )

    def reject(self, state: FactoryState) -> Updates:
        current = self.current(state)
        entry = {
            **current,
            **state["failure"],
            "phase5": state.get("phase5"),
            "phase6": state.get("phase6"),
            "validation": state.get("validation"),
        }
        return (
            {"rejected": [*state["rejected"], entry], "current": None, "failure": None},
            [],
            False,
        )

    def check_completion(self, state: FactoryState) -> Updates:
        reason = None
        if len(state["accepted"]) >= self.options.target:
            reason = "target_reached"
        elif time.time() - state["started_at"] >= self.options.overall_timeout:
            reason = "overall_duration_exhausted"
        elif state["considered"] >= self.options.candidate_budget:
            reason = "candidate_budget_exhausted"
        elif not state["pool"] and not (
            self.options.discovery and not state["discovery_outputs"]
        ):
            if self.options.reuse_only:
                reason = "reused_artifacts_exhausted"
            elif state["rounds"] >= self.options.discovery_rounds:
                reason = "discovery_round_budget_exhausted"
            elif (
                self.options.candidate_budget
                - max(state["generated"], state["considered"])
                < 6
            ):
                reason = "candidate_budget_below_discovery_minimum"
        return {"stop_reason": reason}, [], False

    def finalize(self, state: FactoryState) -> Updates:
        reason = state["stop_reason"]
        status = "partial"
        if reason == "target_reached":
            status = "completed"
        elif (
            (state.get("failure") or {}).get("fatal")
            and not state.get("accepted")
            and reason
            not in {
                "model_call_budget_exhausted",
                "downstream_model_budget_reserved",
                "insufficient_model_budget_for_discovery_and_candidate",
                "insufficient_model_budget_for_candidate",
                "overall_duration_exhausted",
                "stage_timeout",
            }
        ):
            status = "failed"
        return {"status": status, "finished_at": time.time()}, [], False


def compile_workflow(workflow: FactoryWorkflow, checkpointer):
    graph = StateGraph(FactoryState)
    nodes = {
        "initialize_run": workflow.initialize_run,
        "initialize_repository": workflow.initialize_repository,
        "analyze_repository": workflow.analyze_repository,
        "discover_candidates": workflow.discover_candidates,
        "check_completion": workflow.check_completion,
        "select_candidate": workflow.select_candidate,
        "review_candidate": workflow.review_candidate,
        "prepare_requirements_and_tests": workflow.phase5,
        "verify_baseline": workflow.verify_baseline,
        "generate_reference_solution": workflow.phase6,
        "verify_reference_solution": workflow.verify_solution,
        "diagnose_test_failure": workflow.diagnose_test_failure,
        "package_harbor_task": workflow.package,
        "validate_with_harbor": workflow.validate,
        "accept_candidate": workflow.accept,
        "handle_failure": workflow.handle_failure,
        "reject_candidate": workflow.reject,
        "finalize_report": workflow.finalize,
    }
    for label, node in nodes.items():
        graph.add_node(label, workflow.wrap(label, node))
    graph.add_edge(START, "initialize_run")

    def route(state: FactoryState) -> str:
        return "failure" if state.get("failure") else "success"

    for source, dest in (
        ("initialize_run", "initialize_repository"),
        ("initialize_repository", "analyze_repository"),
        ("analyze_repository", "check_completion"),
        ("discover_candidates", "check_completion"),
        ("select_candidate", "review_candidate"),
        ("review_candidate", "prepare_requirements_and_tests"),
        ("prepare_requirements_and_tests", "verify_baseline"),
        ("verify_baseline", "generate_reference_solution"),
        ("generate_reference_solution", "verify_reference_solution"),
        ("diagnose_test_failure", "verify_baseline"),
        ("package_harbor_task", "validate_with_harbor"),
        ("validate_with_harbor", "accept_candidate"),
        ("accept_candidate", "check_completion"),
        ("reject_candidate", "check_completion"),
    ):
        graph.add_conditional_edges(
            source, route, {"success": dest, "failure": "handle_failure"}
        )

    def after_solution(state: FactoryState) -> str:
        if not state.get("failure"):
            return "package"
        if (
            state["failure"]["category"] == "feature_behavior"
            and not state.get("recovery_pass")
            and not workflow.options.phase6
            and workflow.options.repairs
        ):
            return "diagnose"
        return "failure"

    graph.add_conditional_edges(
        "verify_reference_solution",
        after_solution,
        {
            "package": "package_harbor_task",
            "diagnose": "diagnose_test_failure",
            "failure": "handle_failure",
        },
    )

    def next_candidate(state: FactoryState) -> str:
        if state.get("stop_reason"):
            return "finish"
        return "select" if state["pool"] else "discover"

    graph.add_conditional_edges(
        "check_completion",
        next_candidate,
        {
            "finish": "finalize_report",
            "select": "select_candidate",
            "discover": "discover_candidates",
        },
    )

    def after_failure(state: FactoryState) -> str:
        if state.get("stop_reason"):
            return "finish"
        return "reject" if state.get("failure") else "retry"

    graph.add_conditional_edges(
        "handle_failure",
        after_failure,
        {
            "finish": "finalize_report",
            "reject": "reject_candidate",
            "retry": "validate_with_harbor",
        },
    )
    graph.add_edge("finalize_report", END)
    return graph.compile(checkpointer=checkpointer)
