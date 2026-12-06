from dataclasses import replace
from types import SimpleNamespace

import pytest
from test_phase5 import COMPAT_ID, FEATURE_ID, REGRESSION_ID, _runs
from test_phase6 import _passing

from task_factory.mutation import apply_mutant, classify, metrics, mutants
from task_factory.quality import overlap, same_validation


def test_mutations_only_target_changed_code(tmp_path):
    src = tmp_path / "src/click/sample.py"
    src.parent.mkdir(parents=True)
    original = "def rule(x):\n    if x < 9:\n        return x\n"
    reference = original.replace("x < 9", "x <= 9").replace("return x", "return -x")
    src.write_text(reference)
    choices = mutants("src/click/sample.py", original, reference)
    assert {item.operator for item in choices} == {
        "invert_condition",
        "reverse_numeric_direction",
        "change_boundary",
    }
    apply_mutant(tmp_path, choices[0], {"src/click/sample.py"})
    assert "return x" in src.read_text()
    with pytest.raises(ValueError, match="Unsafe"):
        apply_mutant(
            tmp_path, replace(choices[0], path="../sample.py"), {"../sample.py"}
        )
    with pytest.raises(SyntaxError):
        apply_mutant(
            tmp_path,
            replace(choices[0], before="x", after="(", end=choices[0].start + 1),
            {"src/click/sample.py"},
        )


@pytest.mark.parametrize(
    ("mode", "expected"),
    [
        ("feature", "killed_by_feature"),
        ("missing_raise", "killed_by_feature"),
        ("legacy", "regression_only"),
        ("pass", "survived"),
        ("import", "invalid_mutation"),
        ("crash", "infrastructure_failure"),
        ("skip", "inconclusive"),
    ],
)
def test_classify_mutants(mode, expected):
    baseline = _runs()["regression"]
    inputs = SimpleNamespace(
        feature_ids=[FEATURE_ID],
        compatibility_ids=[COMPAT_ID],
        regression_ids=[REGRESSION_ID],
        baseline_regression=baseline,
    )
    runs = _passing()
    if mode == "feature":
        runs = _runs()
    if mode == "missing_raise":
        runs = _runs()
        runs["feature"].outcomes[FEATURE_ID][1].update(
            exception="Failed", message="DID NOT RAISE <class 'LookupError'>"
        )
    if mode == "legacy":
        runs["feature"].outcomes[COMPAT_ID] = _runs()["feature"].outcomes[FEATURE_ID]
    if mode == "import":
        runs = _runs()
        runs["feature"].outcomes[FEATURE_ID][1]["exception"] = "ImportError"
    if mode == "crash":
        runs["feature"] = replace(runs["feature"], exit_code=137)
    if mode == "skip":
        runs["feature"].outcomes[FEATURE_ID] = [
            {"phase": "call", "outcome": "skipped", "xfail": False}
        ]
    assert classify(runs, inputs)[0] == expected


def test_metrics_preserve_survivors_and_exclude_nonbehavioral_results():
    result = metrics(
        [
            {"status": name}
            for name in (
                "killed_by_feature",
                "regression_only",
                "survived",
                "equivalent",
                "suspected_equivalent",
                "invalid_mutation",
            )
        ]
    )
    assert result["valid_non_equivalent"] == 3
    assert result["overall_detection_rate"] == 2 / 3
    assert result["feature_detection_rate"] == 1 / 3
    assert metrics([])["feature_detection_rate"] is None


def test_repeatability_and_overlap():
    row = {"reward": 0.0, "counts": {"tests": 1}, "outcomes": {"missing_ids": []}}
    report = {"accepted": True, "nop": row, "oracle": {**row, "reward": 1.0}}
    assert same_validation(report, report)
    assert not same_validation(
        report, {**report, "nop": {**row, "outcomes": {"missing_ids": ["x"]}}}
    )
    left = SimpleNamespace(proposed_behavior="Show a stable rank order!")
    assert overlap(left, SimpleNamespace(proposed_behavior="show a stable rank order"))
    assert not overlap(
        left, SimpleNamespace(proposed_behavior="Parse dates in a custom timezone")
    )


def test_collection_selects_five_independent_packages(tmp_path, monkeypatch):
    import os

    from task_factory import quality
    from task_factory.factory_services import write_json

    original = tmp_path / "raw"
    original.mkdir()
    entries = []
    for number in range(6):
        name = f"click-candidate-{number:03d}"
        package = original / name
        package.mkdir()
        (package / "instruction.md").write_text(name)
        write_json(original / f"{name}.packaging.json", {})
        validation = original / f"{name}.json"
        write_json(validation, {"harbor_version": "0.25.0", "elapsed_seconds": 1})
        entries.append(
            {"package": str(package), "validation": str(validation), "title": name}
        )

    class Specification(SimpleNamespace):
        def model_dump(self):
            return vars(self)

    def verified(manager, package, validation):
        ident = package.name
        candidate = Specification(
            proposed_behavior=ident,
            feature_domain=ident,
            source_files=[],
            user_facing_api_changes=[],
        )
        return (
            {
                "base_commit": "a" * 40,
                "phase5_directory": "p5",
                "phase6_directory": "p6",
            },
            {"changed_files": [], "discovery_directory": "discover"},
            candidate,
            SimpleNamespace(assessment=Specification()),
            {"package_checksum": ident},
        )

    monkeypatch.setattr(quality, "verified", verified)
    monkeypatch.setattr(
        quality,
        "inspect_package",
        lambda path, manager: SimpleNamespace(digest=path.name),
    )
    run = tmp_path / "run.json"
    write_json(run, {"accepted": entries})
    for folder, timestamp in (("z-older", 1), ("a-newer", 2)):
        directory = tmp_path / folder
        directory.mkdir()
        report_path = directory / "quality_report.json"
        write_json(
            report_path,
            {
                "mode": "mutate",
                "package_checksum": entries[0]["title"],
                "original_validation": entries[0]["validation"],
                "metrics": {"attempts": timestamp},
                "stop_reason": None,
            },
        )
        os.utime(report_path, (timestamp, timestamp))
    report = quality.collect(None, run, tmp_path / "collection")
    assert report["complete"] and len(report["selected"]) == 5
    assert len({entry["collected_package"] for entry in report["selected"]}) == 5
    assert all((original / entry["title"]).is_dir() for entry in entries)
    assert report["selected"][0]["mutation"]["metrics"]["attempts"] == 2


def test_deterministic_mutations_cover_count_and_integer_fallback():
    source = "def count(items):\n    try:\n        return len(items)\n    except TypeError:\n        return 0\n"
    choices = mutants("src/click/sample.py", "", source)
    assert {item.operator: item.after for item in choices} == {
        "increment_count": "(len(items)) + 1",
        "replace_count_with_zero": "0",
        "increment_integer_result": "1",
    }


def test_override_and_loop_mutations_change_only_the_relevant_expression():
    source = "def rule(x):\n    while x > 0:\n        return x if x != 4 else 0\n"
    choices = mutants("src/click/sample.py", "", source)
    edits = {item.operator: (item.before, item.after) for item in choices}
    assert edits["skip_loop"] == ("x > 0", "False")
    assert edits["ignore_override"] == ("x if x != 4 else 0", "0")


def test_mutations_can_ignore_a_forwarded_boolean_and_flip_its_default():
    source = "def render(keep=True):\n    return wrapper(keep=keep)\n"
    choices = mutants("src/click/sample.py", "", source)
    assert {(item.operator, item.before, item.after) for item in choices} == {
        ("flip_boolean_default", "True", "False"),
        ("ignore_boolean_override", "keep", "False"),
        ("ignore_boolean_override", "keep", "True"),
    }
