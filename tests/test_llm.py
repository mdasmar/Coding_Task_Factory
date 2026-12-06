import json
import logging
from pathlib import Path

import httpx
import pytest
from pydantic import BaseModel

from task_factory.llm import ChatModel, FakeModel, ModelError, ModelSettings


class Answer(BaseModel):
    count: int


def settings(**overrides: str) -> ModelSettings:
    return ModelSettings.load(
        environ={
            "TASK_FACTORY_LLM_MODEL": "example-model",
            "TASK_FACTORY_LLM_API_KEY": "secret-test-value",
            **overrides,
        }
    )


def completion(content: str) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "choices": [{"finish_reason": "stop", "message": {"content": content}}],
            "usage": {"prompt_tokens": 11, "completion_tokens": 3, "total_tokens": 14},
        },
    )


def test_config_overrides_and_secret_settings(tmp_path: Path) -> None:
    config = tmp_path / "factory.toml"
    config.write_text(
        '[llm]\nprovider = "groq"\nmodel = "from-config"\nmax_tokens = 32\n'
    )
    result = ModelSettings.load(
        config,
        environ={
            "GROQ_API_KEY": "secret-test-value",
            "TASK_FACTORY_LLM_MODEL": "from-env",
            "TASK_FACTORY_LLM_TEMPERATURE": "0.5",
        },
    )
    assert (result.provider, result.model, result.max_tokens, result.temperature) == (
        "groq",
        "from-env",
        32,
        0.5,
    )
    assert "secret-test-value" not in repr(result)
    assert "api_key" not in result.model_dump()
    with pytest.raises(ModelError, match="missing model API key"):
        ModelSettings.load(config, environ={})
    config.write_text('[llm]\napi_key = "secret-test-value"\n')
    with pytest.raises(ModelError, match="environment variables"):
        ModelSettings.load(config, environ={})


@pytest.mark.parametrize(
    ("provider", "host", "mode"),
    [
        ("openai", "api.openai.com", "json_object"),
        ("groq", "api.groq.com", "text"),
    ],
)
def test_provider_response(
    provider: str, host: str, mode: str, caplog: pytest.LogCaptureFixture
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        assert request.url.host == host
        assert request.headers["Authorization"] == "Bearer secret-test-value"
        assert payload["max_completion_tokens"] == 1024
        assert ("response_format" in payload) == (mode == "json_object")
        assert "JSON" in payload["messages"][0]["content"]
        return completion('{"count": 3}')

    caplog.set_level(logging.INFO, logger="task_factory.llm")
    model = ChatModel(
        settings(
            TASK_FACTORY_LLM_PROVIDER=provider,
            TASK_FACTORY_LLM_RESPONSE_MODE=mode,
        ),
        transport=httpx.MockTransport(handler),
    )
    assert model.complete("private prompt", Answer).count == 3
    assert "total_tokens': 14" in caplog.text
    assert "elapsed_ms=" in caplog.text
    assert "secret-test-value" not in caplog.text
    assert "private prompt" not in caplog.text


def test_retries_timeout_and_invalid_output(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("task_factory.llm.time.sleep", lambda _: None)
    outcomes = iter(
        [None, completion('{"count": "wrong"}'), completion('{"count": 9}')]
    )

    def handler(request: httpx.Request) -> httpx.Response:
        response = next(outcomes)
        if response is None:
            raise httpx.ReadTimeout("hidden request detail", request=request)
        return response

    model = ChatModel(settings(), transport=httpx.MockTransport(handler))
    assert model.complete("prompt", Answer).count == 9


def test_invalid_output_and_http_errors_are_sanitized() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(401, text="secret-test-value")

    model = ChatModel(settings(), transport=httpx.MockTransport(handler))
    with pytest.raises(ModelError, match=r"\(http_401\)") as error:
        model.complete("prompt", Answer)
    assert "secret-test-value" not in str(error.value)
    assert calls == 1
    invalid = ChatModel(
        settings(TASK_FACTORY_LLM_MAX_ATTEMPTS="1"),
        transport=httpx.MockTransport(lambda _: completion("secret-test-value")),
    )
    with pytest.raises(ModelError, match="invalid_structured_output") as error:
        invalid.complete("prompt", Answer)
    assert "secret-test-value" not in str(error.value)


def test_fake_uses_the_same_validation() -> None:
    model = FakeModel(['{"count": 2}', '{"count": "wrong"}'])
    assert model.complete("hello", Answer) == Answer(count=2)
    with pytest.raises(ModelError, match="JSON schema"):
        model.complete("second", Answer)
    assert model.prompts == ["hello", "second"]


def test_input_budget_is_checked_before_request() -> None:
    def unexpected_request(_: httpx.Request) -> httpx.Response:
        pytest.fail("An oversized prompt reached the provider")

    model = ChatModel(
        settings(TASK_FACTORY_LLM_MAX_PROMPT_CHARS="200"),
        transport=httpx.MockTransport(unexpected_request),
    )
    with pytest.raises(ModelError, match="character budget"):
        model.complete("x" * 201, Answer)


@pytest.mark.parametrize(
    ("operation", "override", "expected"),
    [
        ("feature_review", "", 90),
        ("test_generation", "", 180),
        ("solution_generation", "", 240),
        ("test_repair", "95", 95),
    ],
)
def test_request_timeout_defaults_and_override(operation, override, expected):
    from task_factory.llm import MODEL_OPERATION

    def handler(request):
        assert request.extensions["timeout"]["read"] == expected
        return completion('{"count": 1}')

    token = MODEL_OPERATION.set(operation)
    try:
        model = ChatModel(
            settings(TASK_FACTORY_LLM_TIMEOUT_SECONDS=override),
            transport=httpx.MockTransport(handler),
        )
        assert model.complete("prompt", Answer).count == 1
    finally:
        MODEL_OPERATION.reset(token)


def test_timeout_exhaustion_counts_each_real_attempt(monkeypatch, tmp_path):
    import sqlite3

    from task_factory.factory_journal import Journal
    from task_factory.llm import MODEL_ATTEMPTS, ModelTimeoutError

    monkeypatch.setattr("task_factory.llm.time.sleep", lambda _: None)

    def handler(request):
        raise httpx.ReadTimeout("private provider detail", request=request)

    with sqlite3.connect(tmp_path / "journal.sqlite") as db:
        journal = Journal(db, "fixture", 2)
        token = MODEL_ATTEMPTS.set(journal)
        try:
            model = ChatModel(
                settings(TASK_FACTORY_LLM_MAX_ATTEMPTS="2"),
                transport=httpx.MockTransport(handler),
            )
            with pytest.raises(ModelTimeoutError, match=r"after 2 attempt"):
                model.complete("prompt", Answer)
        finally:
            MODEL_ATTEMPTS.reset(token)
        assert journal.metrics()["model_calls"] == 2
        assert journal.metrics()["model_outcomes"] == ["timeout", "timeout"]


@pytest.mark.parametrize(
    ("response_status", "error_class", "outcome"),
    [
        (408, "ModelTimeoutError", "http_408"),
        (None, "ModelTransportError", "transport_error"),
    ],
)
def test_exhausted_transport_is_distinct_from_quality_failure(
    monkeypatch, response_status, error_class, outcome
):
    from task_factory import llm

    monkeypatch.setattr("task_factory.llm.time.sleep", lambda _: None)
    attempts = []

    def handler(request):
        attempts.append(request)
        if response_status is None:
            raise httpx.ConnectError("private transport detail", request=request)
        return httpx.Response(response_status, text="private transport detail")

    model = ChatModel(
        settings(TASK_FACTORY_LLM_MAX_ATTEMPTS="2"),
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(getattr(llm, error_class), match=outcome) as failure:
        model.complete("prompt", Answer)
    assert "private transport detail" not in str(failure.value)
    assert len(attempts) == 2
