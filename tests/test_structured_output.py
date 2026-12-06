import json
import logging

import httpx
import pytest

from task_factory.discovery import DiscoveryFocus
from task_factory.llm import ChatModel, ModelError, ModelSettings

AZURE = {
    "LLM_PROVIDER": "azure_openai",
    "AZURE_OPENAI_ENDPOINT": "https://fixture.openai.azure.com",
    "AZURE_OPENAI_DEPLOYMENT": "test-deployment",
    "AZURE_OPENAI_API_KEY": "test-placeholder-secret",
}


def completion(
    content: str | None, *, finish: str = "stop", refusal: str | None = None
):
    return httpx.Response(
        200,
        json={
            "id": "fixture",
            "object": "chat.completion",
            "created": 0,
            "model": "test-deployment",
            "choices": [
                {
                    "index": 0,
                    "finish_reason": finish,
                    "message": {
                        "role": "assistant",
                        "content": content,
                        "refusal": refusal,
                    },
                }
            ],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
        },
    )


@pytest.mark.parametrize(
    ("content", "error_type"),
    [
        ('{"symbols": [', "json_invalid"),
        ("{}", "missing"),
        ('{"symbols": [], "sensitive-field": "test-placeholder-secret"}', "too_short"),
        (None, "empty_content"),
        (" ", "empty_content"),
    ],
)
def test_json_mode_retries_with_sanitized_feedback(
    content, error_type, monkeypatch, caplog
):
    monkeypatch.setattr("task_factory.llm.time.sleep", lambda _: None)
    caplog.set_level(logging.INFO, logger="task_factory.llm")
    payloads = []

    def handle(request):
        payloads.append(json.loads(request.content))
        return (
            completion(content)
            if len(payloads) == 1
            else completion('{"symbols":["Command"]}')
        )

    settings = ModelSettings.load(
        environ={**AZURE, "TASK_FACTORY_LLM_RESPONSE_MODE": "json_object"}
    )
    model = ChatModel(settings, transport=httpx.MockTransport(handle))
    assert model.complete("private input", DiscoveryFocus).symbols == ["Command"]
    assert len(payloads) == 2
    assert (
        "prior response was empty or invalid" in payloads[1]["messages"][0]["content"]
    )
    assert error_type in caplog.text
    assert "schema=DiscoveryFocus operation=feature_generation.focus" in caplog.text
    assert "model=test-deployment" in caplog.text
    assert "finish_reason=stop" in caplog.text
    assert "content_length=" in caplog.text and "total_tokens" in caplog.text
    for secret in ("test-placeholder-secret", "private input", "sensitive-field"):
        assert secret not in caplog.text
        assert secret not in payloads[1]["messages"][0]["content"]


@pytest.mark.parametrize(
    ("finish", "refusal", "outcome"),
    [
        ("length", None, "truncated_output"),
        ("content_filter", None, "content_filtered"),
        ("stop", "private refusal", "refusal"),
    ],
)
def test_terminal_finish_reasons_take_priority_over_json(
    finish, refusal, outcome, caplog
):
    calls = []

    def handle(request):
        calls.append(request)
        return completion("{broken", finish=finish, refusal=refusal)

    model = ChatModel(
        ModelSettings.load(environ=AZURE), transport=httpx.MockTransport(handle)
    )
    with pytest.raises(ModelError, match=outcome):
        model.complete("probe", DiscoveryFocus)
    assert len(calls) == 1
    assert "json_invalid" not in caplog.text
    assert "private refusal" not in caplog.text


def test_native_sdk_parsing_keeps_local_constraints_and_omits_blank_settings(
    monkeypatch, caplog
):
    monkeypatch.setattr("task_factory.llm.time.sleep", lambda _: None)
    calls = []

    def handle(request):
        payload = json.loads(request.content)
        calls.append(payload)
        assert payload["model"] == "test-deployment"
        assert "temperature" not in payload
        assert "max_completion_tokens" not in payload
        format_ = payload["response_format"]
        assert format_["type"] == "json_schema"
        assert format_["json_schema"]["name"] == "DiscoveryFocus"
        assert format_["json_schema"]["strict"] is True
        wire = format_["json_schema"]["schema"]
        assert wire["required"] == ["symbols"]
        assert "minItems" not in wire["properties"]["symbols"]
        return completion(
            '{"symbols": []}' if len(calls) == 1 else '{"symbols": ["Command"]}'
        )

    settings = ModelSettings.load(
        environ={
            **AZURE,
            "TASK_FACTORY_LLM_MAX_TOKENS": "",
            "TASK_FACTORY_LLM_TEMPERATURE": "",
        }
    )
    model = ChatModel(settings, transport=httpx.MockTransport(handle))
    result = model.complete("probe", DiscoveryFocus)
    assert type(result) is DiscoveryFocus
    assert result.symbols == ["Command"]
    assert len(calls) == 2 and "too_short" in caplog.text


def test_native_unsupported_falls_back_to_strict_json_mode(monkeypatch):
    monkeypatch.setattr("task_factory.llm.time.sleep", lambda _: None)
    modes = []

    def handle(request):
        modes.append(json.loads(request.content)["response_format"]["type"])
        if len(modes) == 1:
            return httpx.Response(
                400,
                json={
                    "error": {
                        "param": "response_format",
                        "message": "json_schema is not supported.",
                    }
                },
            )
        if len(modes) == 2:
            return completion('{"symbols":[42]}')
        return completion('{"symbols":["Command"]}')

    model = ChatModel(
        ModelSettings.load(environ=AZURE), transport=httpx.MockTransport(handle)
    )
    assert model.complete("probe", DiscoveryFocus).symbols == ["Command"]
    assert modes == ["json_schema", "json_object", "json_object"]
