"""Load a failed graph baseline from its recorded discovery and operation receipt."""

import json
import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from pydantic import ValidationError

from task_factory.factory_journal import artifact_hash
from task_factory.feature_tests import (
    GeneratedTests,
    TestQualityReview,
    coverage_findings,
    quality_findings,
)
from task_factory.requirements_writer import FeatureRequirements


@dataclass(frozen=True)
class BaselineRecovery:
    source: Path
    requirements: FeatureRequirements
    suite: GeneratedTests | None = None
    approved_quality: dict | None = None
    repair_assessment: TestQualityReview | None = None


def read_requirements(instruction: str) -> FeatureRequirements:
    sections = re.split(r"\n\n## ([^\n]+)\n\n", instruction.removesuffix("\n"))
    fields = {
        "Objective": "objective",
        "Current behavior": "current_behavior",
        "Required behavior": "required_behavior",
        "Public API": "public_api",
        "Defaults": "defaults",
        "Backward compatibility": "backward_compatibility",
        "Edge cases and error handling": "edge_cases_and_errors",
    }
    values = {
        fields[name]: value
        for name, value in zip(sections[1::2], sections[2::2], strict=True)
        if name in fields
    }
    headings = dict(zip(sections[1::2], sections[2::2], strict=True))
    criteria = re.split(r"(?m)^\d+\. ", headings.get("Acceptance criteria", ""))[1:]
    values.update(
        title=sections[0].removeprefix("# "),
        acceptance_criteria=[criterion.removesuffix("\n") for criterion in criteria],
        examples=[headings["Examples"]] if "Examples" in headings else [],
    )
    result = FeatureRequirements.model_validate(values)
    if result.markdown() != instruction:
        raise ValueError("Cannot recover requirements without changing the instruction")
    return result


def load_recovery(
    source: Path,
    discovery: Path,
    candidate_id: str,
    key: str,
    commit: str,
    *,
    regenerate_tests: bool = False,
    diagnose_tests: bool = False,
) -> BaselineRecovery:
    if len(source.parents) < 4:
        raise ValueError("Recovery source is not a recorded candidate directory")
    original_run = source.parents[3]
    if source.parent != original_run / "candidates" / key / "phase5":
        raise ValueError("Recovery source does not belong to this discovery candidate")
    identity = json.loads((original_run / "run.json").read_bytes())
    if identity["run_id"] != original_run.name:
        raise ValueError("Recovery run identity differs")
    database = Path(identity["checkpoint"])
    try:
        with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
            receipts = db.execute(
                "SELECT refs FROM factory_operations WHERE run=?",
                (identity["run_id"],),
            ).fetchall()
    except sqlite3.Error as error:
        raise ValueError("Cannot read the recovery run's operation receipts") from error
    recorded = {
        path: digest for (row,) in receipts for path, digest in json.loads(row).items()
    }
    for path in (source, discovery):
        if recorded.get(str(path)) != artifact_hash(path):
            raise ValueError(
                "Recovery artifact is not covered by a matching run receipt"
            )
    report = json.loads((source / "baseline_report.json").read_bytes())
    if (
        report["candidate_id"] != candidate_id
        or report["base_commit"] != commit
        or not (
            report["passed"] is True
            and (regenerate_tests or diagnose_tests)
            or report["passed"] is False
            and report.get("stage")
            in {"test generation", "test quality", "baseline execution"}
        )
    ):
        raise ValueError(
            "Recovery requires matching Phase 5 evidence and saved requirements"
        )
    requirements = read_requirements(
        (source / "instruction.md").read_bytes().decode("utf-8")
    )
    if regenerate_tests:
        return BaselineRecovery(source, requirements)
    quality = source / "test_quality_review.json"
    if not quality.is_file():
        if report["stage"] == "test generation":
            return BaselineRecovery(source, requirements)
        raise ValueError("Recovery quality evidence is missing")
    quality_report = json.loads(quality.read_bytes())
    attempts = quality_report["attempts"]
    if not attempts:
        raise ValueError("Recovery quality report has no recorded attempts")

    def saved_suite(record: dict) -> GeneratedTests:
        number = record["attempt"]
        if type(number) is not int or number < 1:
            raise ValueError("Invalid saved quality attempt number")
        saved = source / "tests" / f"attempt-{number}"
        return GeneratedTests.model_validate(
            json.loads((saved / "test_expectations.json").read_bytes())
            | {"python_code": (saved / "test_feature.py").read_bytes().decode("utf-8")}
        )

    try:
        original = saved_suite(attempts[0])
    except ValidationError as error:
        if report["stage"] == "test quality" and all(
            item["type"] == "baseline_expectation_mix" for item in error.errors()
        ):
            # Older runs could save this invalid response before structured
            # validation checked the expectation mix. Reuse only requirements.
            return BaselineRecovery(source, requirements)
        raise
    classifications = {item.name: item.baseline for item in original.expectations}
    record, suite = attempts[0], original
    for candidate in reversed(attempts):
        if not candidate.get("assessment"):
            continue
        saved = saved_suite(candidate)
        modes = {item.name: item.baseline for item in saved.expectations}
        if quality_report.get("approved") is True or all(
            modes.get(name) == mode for name, mode in classifications.items()
        ):
            record, suite = candidate, saved
            break
    approved = (
        quality_report
        if report.get("stage") == "baseline execution"
        and quality_report.get("approved") is True
        and record.get("approved") is True
        else None
    )
    saved_review = record.get("assessment")
    repair_assessment = None
    if saved_review and not record.get("approved"):
        assessment = TestQualityReview.model_validate(saved_review)
        reasons = record.get("reasons", [])
        # A semantic verdict blocked solely by evidence formatting can be reused
        # when the stored citation now passes deterministic validation.
        corrected_formatting = (
            reasons
            and any(
                reason.startswith(
                    (
                        "Invalid compatibility assertion evidence:",
                        "Compatibility test does not exercise the quoted API:",
                    )
                )
                for reason in reasons
            )
            and all(
                reason.startswith(
                    (
                        "Invalid compatibility assertion evidence:",
                        "Compatibility test does not exercise the quoted API:",
                        "Coverage must reference all and only declared test functions.",
                    )
                )
                or reason
                == "Metadata repair changed an existing approved numbered mapping"
                for reason in reasons
            )
            and not quality_findings(assessment)
            and not coverage_findings(requirements, suite, assessment)
        )
        reusable_defects = assessment.defects and all(
            "\x00" not in item.correction and "\x00" not in item.evidence
            for item in assessment.defects
        )
        if reusable_defects or corrected_formatting:
            repair_assessment = assessment
    return BaselineRecovery(source, requirements, suite, approved, repair_assessment)
