import json
import sqlite3

import httpx
import pytest
from test_azure_openai import AZURE_ENV, Reply, _success

from task_factory.execution_budget import RunStop
from task_factory.factory_journal import Journal
from task_factory.factory_state import RunOptions
from task_factory.llm import (
    MODEL_ATTEMPTS,
    MODEL_OPERATION,
    ChatModel,
    ModelTimeoutError,
)
from task_factory.model_routing import ModelRouter, load_model, settings_for


def routed(tmp_path):
    config = tmp_path / "factory.toml"
    config.write_text(
        '[model_profiles.economy]\nmodel="mini-local-alias"\nmax_attempts=1\n'
        '[model_profiles.strong]\nmodel="sol-local-alias"\nreasoning_effort="high"\n'
        '[model_routes.test_repair]\nprimary="economy"\non_invalid_output="strong"\n'
        '[model_routes]\nsolution_generation="strong"\n'
    )
    result = load_model(
        config,
        environ=AZURE_ENV | {"TASK_FACTORY_PROFILE_STRONG_MODEL": "override-sol"},
    )
    assert isinstance(result, ModelRouter)
    return result


@pytest.mark.parametrize("transport_failure", [False, True])
def test_routing_meters_only_structured_escalation(tmp_path, transport_failure):
    configured = routed(tmp_path)
    assert settings_for(configured, "solution_generation").reasoning_effort == "high"
    assert (
        settings_for(configured, "feature_review").model
        == AZURE_ENV["AZURE_OPENAI_DEPLOYMENT"]
    )
    sent = []

    def handler(request):
        body = json.loads(request.content)
        sent.append(body)
        if body["model"] == "mini-local-alias":
            if transport_failure:
                raise httpx.ReadTimeout("offline")
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {"finish_reason": "stop", "message": {"content": "{}"}}
                    ],
                },
            )
        return _success()

    models = {
        name: ChatModel(
            client.settings.model_copy(update={"response_mode": "json_object"}),
            transport=httpx.MockTransport(handler),
        )
        for name, client in configured.profiles.items()
    }
    model = ModelRouter(configured.default, models, configured.routes)
    with sqlite3.connect(":memory:") as db:
        journal = Journal(db, "fixture", 5)
        operation = MODEL_OPERATION.set("test_repair")
        observer = MODEL_ATTEMPTS.set(journal)
        try:
            if transport_failure:
                with pytest.raises(ModelTimeoutError):
                    model.complete("reply", Reply)
            else:
                assert model.complete("reply", Reply).ok
                assert sent[1]["reasoning_effort"] == "high"
            assert [body["model"] for body in sent] == (
                ["mini-local-alias"]
                if transport_failure
                else ["mini-local-alias", "override-sol"]
            )
            assert journal.metrics()["model_calls"] == len(sent)
            assert journal.metrics()["model_call_details"][-1]["reasoning_effort"] == (
                None if transport_failure else "high"
            )
        finally:
            MODEL_OPERATION.reset(operation)
            MODEL_ATTEMPTS.reset(observer)


def test_inflight_candidate_attempt_survives_journal_reopen(tmp_path):
    limits = RunOptions(candidate_model_budget=1)
    path = tmp_path / "run.sqlite"
    with sqlite3.connect(path) as db:
        journal = Journal(db, "fixture", 5, limits=limits)
        journal.candidate = "candidate"
        journal.start("azure_openai", "fixture", "test_generation", 1)
    with sqlite3.connect(path) as db:
        journal = Journal(db, "fixture", 5, limits=limits)
        journal.candidate = "candidate"
        with pytest.raises(RunStop, match="candidate_model_budget_exhausted"):
            journal.start("azure_openai", "fixture", "test_repair", 1)
        assert journal.metrics()["model_outcomes"] == [None]
