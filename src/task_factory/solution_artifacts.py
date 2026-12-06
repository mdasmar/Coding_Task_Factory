"""Load and cross-check immutable inputs from a successful Phase 5 run."""

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

from task_factory.feature_tests import GeneratedTests, inspect_tests
from task_factory.phase5_baseline import SuiteRun, classify_baseline


def checksum(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@dataclass(frozen=True)
class SolutionInputs:
    candidate_id: str
    instruction: str
    tests: bytes
    feature_ids: list[str]
    compatibility_ids: list[str]
    regression_ids: list[str]
    baseline_regression: SuiteRun
    checksums: dict[str, str]


def load_phase5(
    directory: Path, commit: str, regression_ids: list[str]
) -> SolutionInputs:
    hashes: dict[str, str] = {}

    def read(name: str) -> bytes:
        path = directory / name
        if not path.is_file() or path.resolve() != directory.resolve() / name:
            raise ValueError(f"Missing or unsafe Phase 5 artifact: {name}")
        data = path.read_bytes()
        if not data.strip():
            raise ValueError(f"Empty Phase 5 artifact: {name}")
        hashes[name] = checksum(data)
        return data

    def load(name: str):
        return json.loads(read(name))

    report = load("baseline_report.json")
    if report.get("passed") is not True:
        raise ValueError("Phase 5 baseline validation did not pass")
    if report.get("base_commit") != commit:
        raise ValueError("Phase 5 base commit does not match the configured pin")
    candidate_id = report.get("candidate_id")
    if not isinstance(candidate_id, str):
        raise ValueError("Phase 5 report has no candidate ID")
    quality = load("test_quality_review.json")
    if quality.get("approved") is not True or quality.get("reasons") != []:
        raise ValueError("Phase 5 test quality was not approved")
    instruction = read("instruction.md").decode()
    if not instruction.startswith("# ") or "## Acceptance criteria" not in instruction:
        raise ValueError("Phase 5 instruction lacks its title or acceptance criteria")
    tests = read("tests/test_feature.py")
    expectations = read("test_expectations.json")
    if attempts := quality.get("attempts"):
        last = attempts[-1]
        number = last.get("attempt")
        if (
            type(number) is not int
            or not 1 <= number <= 3
            or last.get("approved") is not True
        ):
            raise ValueError("Phase 5 repair history has no valid final approval")
        if (
            read(f"tests/attempt-{number}/test_feature.py") != tests
            or read(f"tests/attempt-{number}/test_expectations.json") != expectations
        ):
            raise ValueError("Phase 5 tests disagree with the approved repair attempt")
    suite = GeneratedTests.model_validate(
        {**json.loads(expectations), "python_code": tests.decode()}, strict=True
    )
    inspect_tests(suite)
    runs = {}
    for name in ("collection", "feature", "regression"):
        read(f"{name}.log")
        collected = load(f"{name}/test_ids.json")
        runs[name] = SuiteRun(
            report.get("exit_codes", {}).get(name, -1),
            collected["selected"],
            collected["names"],
            load(f"{name}/outcomes.json"),
        )
    actual = classify_baseline(runs, suite, regression_ids)
    for key in ("fail_to_pass", "pass_to_pass", "backward_compatibility"):
        if load(f"{key}.json") != actual[key] or report.get(key) != actual[key]:
            raise ValueError(
                f"Phase 5 test IDs disagree with the recorded execution: {key}"
            )
    if not actual["passed"] or actual["collected_feature_ids"] != report.get(
        "collected_feature_ids"
    ):
        raise ValueError("Saved pytest evidence does not validate the Phase 5 baseline")
    return SolutionInputs(
        candidate_id,
        instruction,
        tests,
        actual["fail_to_pass"],
        actual["backward_compatibility"],
        actual["pass_to_pass"],
        runs["regression"],
        hashes,
    )
