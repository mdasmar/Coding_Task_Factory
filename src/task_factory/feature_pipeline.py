"""Run discovery and review against a fresh upstream Git snapshot."""

import subprocess
import tempfile
from collections.abc import Sequence
from pathlib import Path

from pydantic import BaseModel

from task_factory.analysis import RepositoryIndex
from task_factory.discovery import FeatureCandidate, generate_candidates
from task_factory.feature_review import FeatureReviewer, ReviewDecision
from task_factory.llm import StructuredModel
from task_factory.repository import CLICK_URL, RepositoryManager, git, verify_clean


def run_feature_review(
    manager: RepositoryManager, model: StructuredModel, count: int = 8
) -> Path:
    pin = manager.require_baseline()
    if manager.workspace.is_symlink():
        raise ValueError("The workspace directory cannot be a symlink")
    manager.workspace.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=manager.workspace) as temporary:
        upstream_repo = Path(temporary) / "upstream"
        subprocess.run(
            [
                "git",
                "clone",
                "--depth=1",
                "--no-checkout",
                "--",
                CLICK_URL,
                str(upstream_repo),
            ],
            check=True,
            timeout=120,
        )
        upstream_revision = git(upstream_repo, "rev-parse", "HEAD")
        upstream_ref = git(upstream_repo, "symbolic-ref", "HEAD")
        base = RepositoryIndex(manager.repo, pin.base_commit)
        upstream = RepositoryIndex(upstream_repo, upstream_revision)
        output = Path(tempfile.mkdtemp(prefix="feature-review-", dir=manager.workspace))
        _save(
            output / "upstream.json",
            UpstreamSnapshot(
                url=CLICK_URL,
                ref=upstream_ref,
                revision=upstream_revision,
            ),
        )
        candidates = generate_candidates(base, model, count)
        _save_many(output / "proposals.json", candidates)
        reviews = review_candidates(candidates, FeatureReviewer(base, upstream, model))
        _save_many(output / "reviews.json", reviews)
    verify_clean(manager.repo, pin.base_commit)
    return output


class UpstreamSnapshot(BaseModel):
    url: str
    ref: str
    revision: str


def review_candidates(
    candidates: Sequence[FeatureCandidate], reviewer: FeatureReviewer
) -> list[ReviewDecision]:
    accepted: list[FeatureCandidate] = []
    decisions: list[ReviewDecision] = []
    for candidate in candidates:
        decision = reviewer.review(candidate, accepted)
        decisions.append(decision)
        if decision.accepted:
            accepted.append(candidate)
    return decisions


def _save(path: Path, record: BaseModel) -> None:
    path.write_text(record.model_dump_json(indent=2) + "\n", encoding="utf-8")


def _save_many(path: Path, records: Sequence[BaseModel]) -> None:
    path.write_text(
        "[\n"
        + ",\n".join(record.model_dump_json(indent=2) for record in records)
        + "\n]\n",
        encoding="utf-8",
    )
