"""JSON-serializable state and budgets for autonomous factory runs."""

from typing import Literal, NotRequired, TypedDict

from pydantic import BaseModel, ConfigDict, Field, model_validator


class RunOptions(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    target: int = Field(default=1, ge=1, le=5)
    pool_size: int = Field(default=6, ge=6, le=20)
    candidate_budget: int = Field(default=12, ge=1, le=100)
    discovery_rounds: int = Field(default=2, ge=0, le=20)
    model_budget: int = Field(default=60, ge=0, le=2000)
    stage_model_budget: int | None = Field(default=None, ge=1, le=2000)
    candidate_model_budget: int | None = Field(default=None, ge=1, le=2000)
    reported_token_budget: int | None = Field(default=None, ge=1)
    reported_cost_budget: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    repairs: int = Field(default=2, ge=0, le=2)
    infrastructure_retries: int = Field(default=1, ge=0, le=2)
    stage_timeout: float = Field(default=1200, gt=0, le=3600)
    harbor_timeout: float = Field(default=600, gt=0, le=3600)
    overall_timeout: float = Field(default=7200, gt=0, le=86400)
    recursion_limit: int = Field(default=500, ge=10, le=4000)
    discovery: str | None = None
    discovery_exclude: tuple[str, ...] = ()
    analysis: str | None = None
    phase5: str | None = None
    regenerate_tests: bool = False
    legacy_probe: str | None = None
    phase6: str | None = None
    package: str | None = None
    validation: str | None = None
    reuse_only: bool = False

    @model_validator(mode="after")
    def validate_reuse(self) -> "RunOptions":
        if self.legacy_probe and self.regenerate_tests:
            raise ValueError(
                "Legacy diagnosis and full test regeneration are mutually exclusive"
            )
        if (self.regenerate_tests or self.legacy_probe) and (
            not self.phase5 or self.phase6 or self.reuse_only
        ):
            raise ValueError(
                "Test regeneration requires a Phase 5 source and must reverify downstream stages"
            )
        if self.validation and not all(
            (self.discovery, self.phase5, self.phase6, self.package)
        ):
            raise ValueError(
                "Validated reuse requires discovery, Phase 5, Phase 6 and package paths"
            )
        if self.reuse_only and not self.validation:
            raise ValueError("No-model reuse requires a recorded Harbor validation")
        if self.phase6 and not self.phase5 or self.phase5 and not self.discovery:
            raise ValueError("Reused stages require their earlier artifacts")
        if self.package and not self.phase6:
            raise ValueError("Package reuse requires the corresponding Phase 6 run")
        return self


class RunIdentity(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    schema_version: Literal[1] = 1
    run_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    root: str
    checkpoint: str
    options: RunOptions


class CandidateRef(TypedDict):
    key: str
    candidate_id: str
    discovery: str
    title: str
    domain: str
    fingerprint: str
    proposal_pool: NotRequired[str]


class Failure(TypedDict):
    category: str
    detail: str
    stage: str
    retryable: bool
    fatal: bool


class FactoryState(TypedDict, total=False):
    schema_version: int
    run_id: str
    options: dict
    started_at: float
    finished_at: float
    repository_url: str
    base_commit: str
    analysis: str
    upstream_revision: str
    pool: list[CandidateRef]
    current: CandidateRef | None
    stage: str
    specification: str | None
    phase5: str | None
    phase6: str | None
    package: str | None
    validation: str | None
    accepted: list[dict]
    rejected: list[dict]
    domains: list[str]
    fingerprints: list[str]
    discovery_outputs: list[str]
    rounds: int
    generated: int
    reused_candidates: int
    considered: int
    reviewed: int
    infra_retries: int
    recovery_pass: int
    retries: dict[str, int]
    model_calls: int
    token_usage: dict[str, int]
    failure: Failure | None
    failure_classes: list[str]
    stop_reason: str | None
    status: Literal["running", "completed", "failed", "partial", "interrupted"]
