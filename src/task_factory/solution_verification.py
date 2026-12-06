"""Compare solution pytest results with the approved baseline evidence."""

from task_factory.phase5_baseline import SuiteRun
from task_factory.solution_artifacts import SolutionInputs


def _same_ids(actual: list[str], expected: list[str]) -> bool:
    return len(actual) == len(expected) and set(actual) == set(expected)


def _phases(records: list[dict]) -> list[tuple]:
    return [(item["phase"], item["outcome"], item["xfail"]) for item in records]


def verify_results(runs: dict[str, SuiteRun], inputs: SolutionInputs) -> dict:
    collection, feature, regression = (
        runs[key] for key in ("collection", "feature", "regression")
    )
    expected = inputs.feature_ids + inputs.compatibility_ids
    reasons = []
    categories = []
    if any(run.exit_code not in {0, 1, 2} for run in runs.values()):
        categories.append("environment")
        reasons.append("Pytest or Docker did not complete normally")
    if (
        collection.exit_code != 0
        or not _same_ids(collection.selected, expected)
        or not _same_ids(feature.selected, expected)
        or collection.names != feature.names
        or set(feature.outcomes) != set(expected)
    ):
        categories.append("feature_behavior")
        reasons.append(
            "Generated test collection or execution differs from approved node IDs"
        )
    groups = {}
    all_passed = [
        ("setup", "passed", False),
        ("call", "passed", False),
        ("teardown", "passed", False),
    ]
    for name, ids in (
        ("feature", inputs.feature_ids),
        ("backward_compatibility", inputs.compatibility_ids),
    ):
        failed = [
            node
            for node in ids
            if _phases(feature.outcomes.get(node, [])) != all_passed
        ]
        groups[name] = {
            "count": len(ids),
            "passed": len(ids) - len(failed),
            "failed_ids": failed,
        }
        if failed:
            categories.append(
                "feature_behavior" if name == "feature" else "backward_compatibility"
            )
            reasons.append(f"{name} tests failed, skipped, or lacked a normal pass")
    if feature.exit_code != 0 and not any(
        groups[name]["failed_ids"] for name in groups
    ):
        categories.append("environment")
        reasons.append(
            "Feature pytest reported a nonzero exit despite recorded test passes"
        )
    original = inputs.baseline_regression.outcomes
    regressions = [
        node
        for node in inputs.regression_ids
        if _phases(regression.outcomes.get(node, [])) != _phases(original[node])
    ]
    if (
        regression.exit_code != 0
        or not _same_ids(regression.selected, inputs.regression_ids)
        or set(regression.outcomes) != set(inputs.regression_ids)
        or regressions
    ):
        categories.append("regression")
        reasons.append(
            "Original regression selection or outcomes differ from the approved baseline"
        )
    groups["regression"] = {
        "count": len(inputs.regression_ids),
        "matched_baseline": len(inputs.regression_ids) - len(regressions),
        "failed_ids": regressions,
    }
    return {
        "passed": not reasons,
        "categories": list(dict.fromkeys(categories)),
        "reasons": reasons,
        "results": groups,
        "exit_codes": {name: run.exit_code for name, run in runs.items()},
    }
