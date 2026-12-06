import json

import httpx
import pytest
from test_llm import completion, settings
from test_phase5 import REQUIREMENTS, _suite

from task_factory.feature_tests import QualityDefect, RepairScopeError, inspect_tests
from task_factory.llm import ChatModel
from task_factory.requirements_writer import FeatureRequirements
from task_factory.test_repair import TargetedEdit, apply_edits, repair_tests

NEGATIVE = """import pytest

def test_feature():
    with pytest.raises((TypeError, ValueError)):
        feature(new_option="invalid")

def test_legacy():
    assert legacy() == "old"
"""
VALID_NEGATIVE = """def test_feature():
    assert feature(new_option="valid") == "valid"
    with pytest.raises((TypeError, ValueError)):
        feature(new_option="invalid")
"""


def negative_suite():
    suite = _suite(NEGATIVE)
    suite.expectations[0].failure_type = "TypeError"
    suite.expectations[
        0
    ].failure_message = "got an unexpected keyword argument 'new_option'"
    return suite


def defect(test="test_feature", **extra):
    return QualityDefect.model_validate(
        {
            "test": test,
            "category": "baseline",
            "criterion_number": 1,
            "evidence": "The test masks a missing API",
            "correction": "Exercise valid input outside the exception guard",
            **extra,
        }
    )


def edit(source, target="test_feature", operation="replace_test"):
    return TargetedEdit(
        target_file="tests/test_feature.py",
        target=target,
        operation=operation,
        replacement=source,
        criterion_number=1,
        reason="Exercise the specified behavior",
    )


def test_missing_api_cannot_be_consumed_and_valid_probe_is_accepted():
    suite = negative_suite()
    with pytest.raises(ValueError, match="mask the missing API"):
        inspect_tests(suite)
    corrected = apply_edits(suite, [edit(VALID_NEGATIVE)], [defect()], 2)
    assert corrected.python_code.endswith(
        'def test_legacy():\n    assert legacy() == "old"\n'
    )
    assert corrected.expectations == suite.expectations


def test_tautological_conditional():
    suite = _suite(
        NEGATIVE.replace(
            '    with pytest.raises((TypeError, ValueError)):\n        feature(new_option="invalid")',
            '    msg = feature()\n    if isinstance(msg, str) and "new_option" in msg:\n'
            '        assert "new_option" in msg\n    assert legacy() == "old"',
        )
    )
    with pytest.raises(ValueError, match="implied by its if condition"):
        inspect_tests(suite)


def test_authorized_fixture_and_import_preserve_other_functions():
    suite = negative_suite()
    isolation = defect(
        category="isolation", fixture="isolated_state", allow_imports=True
    )
    changes = [
        edit(VALID_NEGATIVE),
        edit("import functools\n", "imports", "add_imports"),
        edit(
            "@pytest.fixture(autouse=True)\ndef isolated_state(monkeypatch):\n"
            "    monkeypatch.setitem(shared_state, 'entry', None)\n",
            "isolated_state",
            "add_fixture",
        ),
    ]
    result = apply_edits(suite, changes, [defect(), isolation], 2)
    assert result.python_code.startswith("import pytest\n\nimport functools")
    assert "@pytest.fixture(autouse=True)" in result.python_code
    assert result.python_code.endswith(
        'def test_legacy():\n    assert legacy() == "old"\n'
    )


@pytest.mark.parametrize(
    "unauthorized",
    [
        edit("def test_legacy():\n    assert legacy() != 'old'", "test_legacy"),
        edit("def test_feature():\n    def invalid\n"),
        edit(VALID_NEGATIVE),
        edit("import os\n", "imports", "add_imports"),
    ],
)
def test_an_invalid_edit_rejects_the_entire_transaction(unauthorized):
    suite = negative_suite()
    with pytest.raises(RepairScopeError):
        apply_edits(suite, [edit(VALID_NEGATIVE), unauthorized], [defect()], 2)
    assert suite.python_code == NEGATIVE


def test_character_limit_splits_independent_edits_and_omits_no_source():
    filler = "    # " + "x" * 1800 + "\n"
    suite = _suite(
        "import click\n\ndef test_feature():\n"
        + filler
        + "    assert click.Command('a').name == 'b'\n\ndef test_legacy():\n"
        + filler
        + "    assert click.Command('a').name == 'a'\n"
    )
    observed = []

    def handler(request):
        messages = json.loads(request.content)["messages"]
        assert sum(len(item["content"]) for item in messages) <= 6200
        data = json.loads(messages[1]["content"].splitlines()[-1])
        assert len(data["defects"]) == 1
        name = data["defects"][0]["test"]
        source = next(item for item in data["source"] if item.startswith("def "))
        assert filler in source
        observed.append(name)
        return completion(json.dumps({"edits": [edit(source, name).model_dump()]}))

    model = ChatModel(
        settings(TASK_FACTORY_LLM_MAX_PROMPT_CHARS="6200"),
        transport=httpx.MockTransport(handler),
    )
    required = FeatureRequirements.model_validate(REQUIREMENTS)
    result = repair_tests(model, required, suite, [defect(), defect("test_legacy")], [])
    assert observed == ["test_feature", "test_legacy"]
    assert result.python_code == suite.python_code
    tiny = ChatModel(
        settings(TASK_FACTORY_LLM_MAX_PROMPT_CHARS="100"),
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(RepairScopeError, match="character cap"):
        repair_tests(tiny, required, suite, [defect()], [])
    assert len(observed) == 2


def test_rejected_transactions_exhaust_existing_cycle_budget(tmp_path):
    from test_phase5 import QUALITY

    from task_factory.llm import FakeModel
    from task_factory.phase5 import _validate_and_repair

    bad = {
        "edits": [
            edit("def test_legacy():\n    assert False", "test_legacy").model_dump()
        ]
    }
    assessment = {**QUALITY, "defects": [defect().model_dump()]}
    model = FakeModel(map(json.dumps, [assessment, bad, bad]))
    with pytest.raises(ValueError, match="Repair batch exceeded its scope"):
        _validate_and_repair(
            model,
            FeatureRequirements.model_validate(REQUIREMENTS),
            [],
            negative_suite(),
            tmp_path,
            2,
        )
    assert len(model.prompts) == 3
    history = json.loads((tmp_path / "test_quality_review.json").read_text())[
        "attempts"
    ]
    assert len(history) == 3 and not any(item["approved"] for item in history)
    assert (tmp_path / "tests/test_feature.py").read_text() == NEGATIVE


def test_quality_review_retries_overlong_nested_fields(monkeypatch):
    from test_phase5 import QUALITY

    from task_factory.feature_tests import review_tests

    record = defect().model_dump()
    responses = [
        {
            **QUALITY,
            "defects": [{**record, "evidence": "e" * 241, "correction": "c" * 241}],
        },
        {**QUALITY, "defects": [record]},
    ]

    def handler(request):
        messages = json.loads(request.content)["messages"]
        assert "target 100–180 characters per field" in messages[1]["content"]
        if len(responses) == 1:
            system = messages[0]["content"]
            assert '"location": ["defects", 0, "evidence"]' in system
            assert '"location": ["defects", 0, "correction"]' in system
            assert '"max_length": 240' in system
            assert "aim for 100–180 characters per field" in system
        return completion(json.dumps(responses.pop(0)))

    monkeypatch.setattr("task_factory.llm.time.sleep", lambda _: None)
    model = ChatModel(settings(), transport=httpx.MockTransport(handler))
    review, reasons = review_tests(
        model, FeatureRequirements.model_validate(REQUIREMENTS), _suite()
    )
    assert not responses
    assert review.defects[0].model_dump() == record
    assert any(record["correction"] in reason for reason in reasons)


def test_isolation_defect_without_fixture_cannot_be_omitted():
    with pytest.raises(RepairScopeError, match="omitted"):
        apply_edits(
            negative_suite(),
            [edit(VALID_NEGATIVE)],
            [defect(), defect("test_legacy", category="isolation")],
            2,
        )


def test_requirements_reject_literal_nul_but_accept_escaped_text():
    with pytest.raises(ValueError, match="escaped text"):
        FeatureRequirements.model_validate(REQUIREMENTS | {"examples": ["caf\x00e9"]})
    FeatureRequirements.model_validate(REQUIREMENTS | {"examples": [r"caf\xe9"]})


def test_generated_response_rejects_all_pass_baseline_metadata():
    data = _suite().model_dump()
    for expectation in data["expectations"]:
        expectation.update(baseline="pass", failure_type="none", failure_message="none")
    with pytest.raises(ValueError, match="fails on the pinned baseline"):
        type(_suite()).model_validate(data)
