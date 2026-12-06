import json

import httpx
import pytest
from pydantic import BaseModel

from task_factory.llm import ChatModel, ModelError, ModelSettings

AZURE_ENV = {
    "LLM_PROVIDER": "azure_openai",
    "TASK_FACTORY_LLM_PROVIDER": "groq",
    "TASK_FACTORY_LLM_MODEL": "underlying-model",
    "TASK_FACTORY_LLM_API_KEY": "legacy-placeholder",
    "AZURE_OPENAI_ENDPOINT": "https://fixture.openai.azure.com",
    "AZURE_OPENAI_DEPLOYMENT": "chat-deployment",
    "AZURE_OPENAI_API_KEY": "azure-placeholder",
}


class Reply(BaseModel):
    ok: bool


def _success() -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "choices": [
                {"finish_reason": "stop", "message": {"content": '{"ok": true}'}}
            ],
            "usage": {"total_tokens": 12},
        },
    )


@pytest.mark.parametrize(
    "mode, suffix", [("json_object", "/"), ("text", "/openai/v1/")]
)
def test_azure_request_and_response(mode: str, suffix: str) -> None:
    settings = ModelSettings.load(
        environ={
            **AZURE_ENV,
            "AZURE_OPENAI_ENDPOINT": AZURE_ENV["AZURE_OPENAI_ENDPOINT"] + suffix,
            "TASK_FACTORY_LLM_RESPONSE_MODE": mode,
            "TASK_FACTORY_LLM_MAX_TOKENS": "64",
            **(
                {"TASK_FACTORY_LLM_TEMPERATURE": "0.4"} if mode == "json_object" else {}
            ),
        }
    )

    def handler(request: httpx.Request) -> httpx.Response:
        assert (
            str(request.url)
            == "https://fixture.openai.azure.com/openai/v1/chat/completions"
        )
        assert request.headers["api-key"] == "azure-placeholder"
        assert "Authorization" not in request.headers
        assert "azure-placeholder" not in repr(settings)
        assert "api_key" not in settings.model_dump()
        body = json.loads(request.content)
        assert body["model"] == "chat-deployment"
        assert body["max_completion_tokens"] == 64
        assert "max_tokens" not in body
        if mode == "json_object":
            assert body["response_format"] == {"type": "json_object"}
            assert body["temperature"] == 0.4
        else:
            assert "response_format" not in body
            assert "temperature" not in body
        return _success()

    assert (
        ChatModel(settings, transport=httpx.MockTransport(handler))
        .complete("ping", Reply)
        .ok
    )


@pytest.mark.parametrize(
    "variable",
    [
        "AZURE_OPENAI_API_KEY",
        "AZURE_OPENAI_ENDPOINT",
        "AZURE_OPENAI_DEPLOYMENT",
    ],
)
def test_azure_requires_its_own_settings(variable: str) -> None:
    env = {**AZURE_ENV, variable: ""}
    with pytest.raises(ModelError, match=variable):
        ModelSettings.load(environ=env)


def test_azure_rejects_invalid_endpoint_without_echoing_it() -> None:
    with pytest.raises(ModelError, match="AZURE_OPENAI_ENDPOINT") as error:
        ModelSettings.load(
            environ={
                **AZURE_ENV,
                "AZURE_OPENAI_ENDPOINT": "https://fixture.invalid/?key=azure-placeholder",
            }
        )
    assert "azure-placeholder" not in str(error.value)


def test_azure_rate_limit_backoff_and_retry_headers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sleeps = []
    monkeypatch.setattr("task_factory.llm.time.sleep", sleeps.append)
    replies = iter(
        [
            httpx.Response(429, headers={"retry-after-ms": "1250"}),
            httpx.Response(429, headers={"Retry-After": "2"}),
            httpx.Response(429),
            _success(),
        ]
    )
    settings = ModelSettings.load(
        environ={**AZURE_ENV, "TASK_FACTORY_LLM_MAX_ATTEMPTS": "4"}
    )
    model = ChatModel(settings, transport=httpx.MockTransport(lambda _: next(replies)))
    assert model.complete("ping", Reply).ok
    assert sleeps == [1.25, 2, 1]


@pytest.mark.parametrize(
    "headers, code, expected_calls, outcome",
    [
        ({}, "insufficient_quota", 1, "quota_exhausted"),
        ({"Retry-After": "600"}, "rate_limit_exceeded", 1, "http_429"),
        ({}, "rate_limit_exceeded", 3, "http_429"),
    ],
)
def test_azure_rate_limit_stops(
    headers: dict[str, str],
    code: str,
    expected_calls: int,
    outcome: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sleeps = []
    monkeypatch.setattr("task_factory.llm.time.sleep", sleeps.append)
    calls = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(
            429,
            headers=headers,
            json={
                "error": {"code": code, "message": "azure-placeholder"},
            },
        )

    model = ChatModel(
        ModelSettings.load(environ=AZURE_ENV), transport=httpx.MockTransport(handler)
    )
    with pytest.raises(ModelError, match=outcome) as error:
        model.complete("ping", Reply)
    assert "azure-placeholder" not in str(error.value)
    assert calls == expected_calls
    assert sleeps == ([0.25, 0.5] if expected_calls == 3 else [])


def test_reasoning_effort_is_opt_in_and_omits_sampling():
    settings = ModelSettings.load(
        environ={
            **AZURE_ENV,
            "AZURE_OPENAI_DEPLOYMENT": "gpt-6.2-sol",
            "TASK_FACTORY_LLM_REASONING_EFFORT": "high",
            "TASK_FACTORY_LLM_TEMPERATURE": "0.4",
        }
    )

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert body["model"] == "gpt-6.2-sol"
        assert body["reasoning_effort"] == "high"
        assert {"temperature", "tools", "max_completion_tokens"}.isdisjoint(body)
        return _success()

    assert (
        ChatModel(settings, transport=httpx.MockTransport(handler))
        .complete("ping", Reply)
        .ok
    )
