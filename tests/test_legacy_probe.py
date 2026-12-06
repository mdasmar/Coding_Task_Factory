import ast

import pytest

from task_factory.feature_tests import GeneratedTests, TestExpectation
from task_factory.legacy_probe import (
    LegacyProbe,
    assertion_failures,
    observation_lines,
    verify_assertion_scope,
)
from task_factory.phase5_baseline import SuiteRun

SOURCE = """
def test_option():
    result = invoke(message="CUSTOM")
    expected = "input\\nCUSTOM\\n"
    assert result.output == expected
    assert result.first == "input"
    assert result.second == "CUSTOM"

def test_legacy():
    assert invoke().output
"""


@pytest.fixture
def probe():
    return LegacyProbe.model_validate(
        {
            "keyword": "message",
            "feature_text": "CUSTOM",
            "legacy_text": "DEFAULT",
            "observations": ("result.first", "result.second"),
            "defect": {
                "test": "test_option",
                "category": "assertion",
                "criterion_number": 1,
                "evidence": "Pinned output uses the second observation.",
                "correction": "Correct the expected observations.",
            },
        }
    )


def test_projection_omits_only_keyword_and_translates_legacy_expectation(probe):
    suite = GeneratedTests(
        python_code=SOURCE,
        expectations=[
            TestExpectation(
                name="test_option",
                baseline="fail",
                failure_type="TypeError",
                failure_message="unexpected keyword",
            ),
            TestExpectation(
                name="test_legacy",
                baseline="pass",
                failure_type="none",
                failure_message="none",
            ),
        ],
    )
    projected = probe.project(suite)
    assert ast.parse(projected).body[0].name == "test_option"
    assert "invoke()" in projected
    assert "CUSTOM" not in projected and "DEFAULT" in projected
    assert len(observation_lines(projected, probe)) == 2
    assert suite.python_code == SOURCE


def test_probed_repair_may_only_change_declared_expected_values(probe):
    verify_assertion_scope(
        SOURCE,
        SOURCE.replace('== "input"', '== ""').replace('== "CUSTOM"', "== expected"),
        probe,
    )
    for weakened in (
        SOURCE.replace('assert result.first == "input"', "pass"),
        SOURCE.replace('== "input"', "== result.first"),
        SOURCE.replace(
            "assert result.output == expected", 'assert result.output == ""'
        ),
    ):
        with pytest.raises(
            ValueError,
            match="existing equality expectations|preserve observable comparisons",
        ):
            verify_assertion_scope(SOURCE, weakened, probe)


def test_probe_requires_failure_at_the_declared_observation():
    node = "test_feature.py::test_option"
    failure = {
        "phase": "call",
        "outcome": "failed",
        "exception": "AssertionError",
        "failure_path": "/app/test_feature.py",
        "failure_line": 5,
    }
    run = SuiteRun(
        1,
        [node],
        {node: "test_option"},
        {
            node: [
                {"phase": "setup", "outcome": "passed"},
                failure,
                {"phase": "teardown", "outcome": "passed"},
            ]
        },
    )
    assert assertion_failures(run, observation_lines={5}) == [node]
    with pytest.raises(ValueError, match="declared observation"):
        assertion_failures(run, observation_lines={4})
    failure["exception"] = "TypeError"
    with pytest.raises(ValueError, match="non-assertion"):
        assertion_failures(run, observation_lines={5})


def test_paired_repair_requires_exact_legacy_invocation_and_observation(probe):
    probe = probe.model_copy(update={"paired": True})
    corrected = SOURCE.replace(
        '    result = invoke(message="CUSTOM")',
        '    _legacy = invoke()\n    result = invoke(message="CUSTOM")',
    ).replace('== "input"', '== _legacy.first.replace("DEFAULT\\n", "CUSTOM\\n")')
    verify_assertion_scope(SOURCE, corrected, probe)
    with pytest.raises(ValueError, match="omitted-keyword"):
        verify_assertion_scope(
            SOURCE,
            corrected.replace("_legacy = invoke()", "_legacy = invoke(42)"),
            probe,
        )
    with pytest.raises(ValueError, match="existing equality"):
        verify_assertion_scope(
            SOURCE, corrected.replace("_legacy.first", "_legacy.second"), probe
        )


def test_inference_requires_pinned_literal_and_exact_baseline_error():
    from task_factory.legacy_probe import infer_legacy_probe

    suite = GeneratedTests(
        python_code=SOURCE,
        expectations=[
            TestExpectation(
                name="test_option",
                baseline="fail",
                failure_type="TypeError",
                failure_message="got an unexpected keyword argument 'message'",
            ),
            TestExpectation(
                name="test_legacy",
                baseline="pass",
                failure_type="none",
                failure_message="none",
            ),
        ],
    )
    args = suite, "test_option", 1, "invoke(*, message=None)", 'Uses "DEFAULT".'
    evidence = 'def invoke():\n    emit("DEFAULT")'
    baseline = "got an unexpected keyword argument 'message'"
    inferred = infer_legacy_probe(*args, [evidence], baseline)
    assert inferred is not None and inferred.paired
    assert inferred.observations == ("result.first", "result.second")
    assert infer_legacy_probe(*args, ['emit("OTHER")'], baseline) is None
    assert infer_legacy_probe(*args, [evidence], "missing member") is None
    assert (
        infer_legacy_probe(*args, [evidence], baseline.replace("message", "other"))
        is None
    )
