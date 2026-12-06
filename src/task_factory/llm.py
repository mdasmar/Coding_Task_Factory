"""Provider-neutral structured model calls with bounded retries."""

import json
import logging
import os
import time
import tomllib
from collections import deque
from collections.abc import Iterable, Mapping
from contextvars import ContextVar
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Literal, Protocol
from urllib.parse import urlsplit

import httpx
from openai import APIConnectionError, APIStatusError, APITimeoutError, OpenAI
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    ValidationError,
    model_validator,
)

from task_factory.execution_budget import bounded_timeout

LOGGER = logging.getLogger(__name__)
MODEL_OPERATION: ContextVar[str | None] = ContextVar("model_operation", default=None)
ENDPOINTS = {
    "openai": "https://api.openai.com/v1/chat/completions",
    "groq": "https://api.groq.com/openai/v1/chat/completions",
}
MAX_RETRY_WAIT = 60
MAX_CORRECTION_ATTEMPTS = 3
OPERATIONS = {
    "DiscoveryFocus": "feature_generation.focus",
    "FeatureDraft": "feature_generation.proposal",
    "ReviewAssessment": "feature_review",
    "FeatureRequirements": "requirement_generation",
    "GeneratedTests": "test_generation",
    "TestQualityReview": "test_quality_review",
}
REQUEST_TIMEOUTS = {
    "feature_generation.focus": 90,
    "feature_generation.proposal": 90,
    "feature_review": 90,
    "requirement_generation": 120,
    "test_generation": 180,
    "test_quality_review": 180,
    "test_coverage_repair": 180,
    "test_repair": 180,
    "solution_generation": 240,
    "solution_repair": 240,
}


def operation_for(schema: type[BaseModel]) -> str:
    return MODEL_OPERATION.get() or OPERATIONS.get(
        schema.__name__, "structured_completion"
    )


FINISH_REASONS = {"stop", "length", "content_filter", "tool_calls", "function_call"}


class ModelError(RuntimeError):
    """A sanitized model configuration, transport, or response error."""


class ModelProviderError(ModelError):
    """The provider rejected the account configuration or exhausted its quota."""

    def __init__(self, outcome: str, message: str) -> None:
        self.category = (
            "model_quota_exhausted"
            if outcome == "quota_exhausted"
            else "invalid_model_credentials"
        )
        super().__init__(message)


class ModelTransportError(ModelError):
    """No usable response arrived after the allowed provider transport attempts."""

    category = "model_transport_failure"


class ModelTimeoutError(ModelTransportError):
    """The request deadline expired across all allowed attempts."""

    category = "model_timeout"


class StructuredOutputError(ModelError):
    """The model did not produce a response that satisfies the requested schema."""


def schema_constraints(model: type[BaseModel]) -> str:
    """Describe the supported schema constraints in prompt-friendly language."""
    schema = model.model_json_schema()

    def describe(field: dict) -> str:
        if "$ref" in field:
            return describe(schema["$defs"][field["$ref"].rsplit("/", 1)[-1]])
        if "enum" in field:
            return ", ".join(field["enum"])
        if "anyOf" in field:
            return " or ".join(describe(item) for item in field["anyOf"])
        if "properties" in field:
            return (
                "object with only these required keys ("
                + "; ".join(
                    f"{name}: {describe(item)}"
                    for name, item in field["properties"].items()
                )
                + ")"
            )
        if field.get("type") == "array":
            return f"{field['minItems']}–{field['maxItems']} items, {describe(field['items'])} each"
        if field.get("type") == "string" and "minLength" in field:
            if "maxLength" in field:
                return f"{field['minLength']}–{field['maxLength']} characters"
            return f"at least {field['minLength']} character(s)"
        return field["type"]

    limits = []
    for name, field in schema["properties"].items():
        if "$ref" in field:
            nested = schema["$defs"][field["$ref"].rsplit("/", 1)[-1]]
            limits.extend(
                f"{name}.{child}: {describe(item)}"
                for child, item in nested["properties"].items()
            )
        else:
            limits.append(f"{name}: {describe(field)}")
    return (
        "Return every required field and only schema keys, including in nested objects. "
        "Trim surrounding whitespace. Apply these exact limits: "
        + "; ".join(limits)
        + "."
    )


class ModelSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True, frozen=True)

    provider: Literal["openai", "groq", "azure_openai"] = "openai"
    model: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,199}$")
    api_key: SecretStr = Field(min_length=1, exclude=True, repr=False)
    temperature: float | None = Field(default=None, ge=0, le=2)
    reasoning_effort: Literal["minimal", "low", "medium", "high", "xhigh"] | None = None
    input_usd_per_million: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    output_usd_per_million: float | None = Field(
        default=None, ge=0, allow_inf_nan=False
    )
    cached_input_usd_per_million: float | None = Field(
        default=None, ge=0, allow_inf_nan=False
    )
    max_tokens: int | None = Field(default=1024, ge=1)
    max_prompt_chars: int = Field(default=24_000, ge=1)
    timeout_seconds: float | None = Field(default=None, gt=0, le=300)
    max_attempts: int = Field(default=3, ge=1, le=5)
    response_mode: Literal["auto", "json_object", "text"] = "json_object"
    azure_endpoint: str | None = Field(default=None, repr=False)

    @model_validator(mode="after")
    def validate_azure_endpoint(self) -> "ModelSettings":
        if self.provider == "azure_openai":
            _azure_chat_url(self.azure_endpoint or "")
        return self

    @classmethod
    def load(
        cls, config: Path | None = None, *, environ: Mapping[str, str] | None = None
    ) -> "ModelSettings":
        env = os.environ if environ is None else environ
        values = {}
        try:
            if config is not None:
                with config.open("rb") as stream:
                    values = tomllib.load(stream).get("llm", {})
                if not isinstance(values, dict) or "api_key" in values:
                    raise ModelError("Use environment variables for the model API key")
            for field in cls.model_fields.keys() - {"api_key"}:
                raw = env.get(f"TASK_FACTORY_LLM_{field.upper()}")
                if raw is None:
                    continue
                if value := raw.strip():
                    values[field] = value
                elif field in {
                    "temperature",
                    "max_tokens",
                    "timeout_seconds",
                    "reasoning_effort",
                }:
                    values[field] = None
            if provider_override := env.get("LLM_PROVIDER", "").strip():
                values["provider"] = provider_override
            provider = values.get("provider", "openai")
            if provider == "azure_openai":
                values.setdefault("max_tokens", None)
                values.setdefault("response_mode", "auto")
                azure_fields = {
                    "api_key": "AZURE_OPENAI_API_KEY",
                    "azure_endpoint": "AZURE_OPENAI_ENDPOINT",
                    "model": "AZURE_OPENAI_DEPLOYMENT",
                }
                missing = []
                for field, variable in azure_fields.items():
                    if value := env.get(variable, "").strip():
                        values[field] = value
                    else:
                        missing.append(variable)
                if missing:
                    raise ModelError(
                        "Missing Azure OpenAI settings: " + ", ".join(missing)
                    )
            else:
                provider_key = (
                    f"{provider.upper()}_API_KEY" if provider in ENDPOINTS else ""
                )
                values["api_key"] = (
                    env.get("TASK_FACTORY_LLM_API_KEY", "").strip()
                    or env.get(provider_key, "").strip()
                )
            return cls.model_validate(values)
        except (OSError, ValueError, TypeError):
            raise ModelError(
                "Invalid model settings or missing model API key"
            ) from None


class StructuredModel(Protocol):
    def complete[T: BaseModel](self, prompt: str, schema: type[T]) -> T: ...


class ModelAttemptObserver(Protocol):
    def start(
        self, provider: str, model: str, operation: str, attempt: int
    ) -> None: ...
    def finish(self, outcome: str, usage: dict[str, int]) -> None: ...


MODEL_ATTEMPTS: ContextVar[ModelAttemptObserver | None] = ContextVar(
    "model_attempt_observer", default=None
)


def _azure_chat_url(endpoint: str) -> str:
    error = (
        "AZURE_OPENAI_ENDPOINT must be an HTTPS resource URL or its /openai/v1 base URL"
    )
    try:
        parsed = urlsplit(endpoint)
    except ValueError:
        raise ModelError(error) from None
    path = parsed.path.rstrip("/")
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.query
        or parsed.fragment
        or path not in {"", "/openai/v1"}
    ):
        raise ModelError(error)
    return f"https://{parsed.netloc}/openai/v1/chat/completions"


def _validate[T: BaseModel](content: str, schema: type[T]) -> T:
    try:
        return schema.model_validate_json(content, strict=True)
    except ValidationError:
        raise StructuredOutputError(
            "Model output did not match the requested JSON schema"
        ) from None


def _native_schema[T: BaseModel](schema: type[T]) -> type[T]:
    """Project provider-incompatible constraints out of the wire schema only."""
    unsupported = {
        "minLength",
        "maxLength",
        "pattern",
        "format",
        "minItems",
        "maxItems",
        "uniqueItems",
        "minimum",
        "maximum",
        "exclusiveMinimum",
        "exclusiveMaximum",
        "multipleOf",
        "patternProperties",
        "minProperties",
        "maxProperties",
    }

    def project(node: object) -> object:
        if isinstance(node, list):
            return [project(item) for item in node]
        if isinstance(node, dict):
            return {
                key: {name: project(value) for name, value in item.items()}
                if key in {"properties", "$defs"}
                else project(item)
                for key, item in node.items()
                if key not in unsupported
            }
        return node

    def model_json_schema(cls, *args, **kwargs):
        return project(schema.model_json_schema(*args, **kwargs))

    return type(
        schema.__name__,
        (schema,),
        {"model_json_schema": classmethod(model_json_schema)},
    )


def _validation_details(error: ValidationError, schema: dict) -> list[dict]:
    known = set()

    def collect(node: object) -> None:
        if isinstance(node, dict):
            known.update(node.get("properties", {}))
            for value in node.values():
                collect(value)
        elif isinstance(node, list):
            for value in node:
                collect(value)

    collect(schema)
    return [
        {
            "location": tuple(
                part if type(part) is int or part in known else "<field>"
                for part in item["loc"]
            ),
            "type": item["type"],
            **{
                bound: item["ctx"][bound]
                for bound in ("min_length", "max_length")
                if type(item.get("ctx", {}).get(bound)) is int
            },
        }
        for item in error.errors(include_input=False, include_url=False)[:12]
    ]


class FakeModel:
    """Return scripted JSON using the same schema validation as live providers."""

    def __init__(self, responses: Iterable[str]) -> None:
        self._responses = deque(responses)
        self.prompts: list[str] = []

    def complete[T: BaseModel](self, prompt: str, schema: type[T]) -> T:
        self.prompts.append(prompt)
        if not self._responses:
            raise ModelError("No scripted model response remains")
        return _validate(self._responses.popleft(), schema)


class ChatModel:
    """Use the OpenAI-compatible chat endpoint for the configured provider."""

    def __init__(
        self, settings: ModelSettings, *, transport: httpx.BaseTransport | None = None
    ):
        self.settings = settings
        self._transport = transport
        self._url = (
            _azure_chat_url(settings.azure_endpoint or "")
            if settings.provider == "azure_openai"
            else ENDPOINTS[settings.provider]
        )

    def complete[T: BaseModel](
        self, prompt: str, schema: type[T], *, attempt_cap: int | None = None
    ) -> T:
        settings = self.settings
        key = settings.api_key.get_secret_value()
        headers = (
            {"api-key": key}
            if settings.provider == "azure_openai"
            else {"Authorization": f"Bearer {key}"}
        )
        json_schema = schema.model_json_schema()
        instructions = "Return a JSON object matching this schema: " + json.dumps(
            json_schema
        )
        if len(prompt) + len(instructions) > settings.max_prompt_chars:
            raise ModelError("Model input exceeds the configured character budget")
        operation = operation_for(schema)
        payload = {
            "model": settings.model,
            "messages": [
                {"role": "system", "content": instructions},
                {"role": "user", "content": prompt},
            ],
        }
        if settings.max_tokens is not None:
            payload["max_completion_tokens"] = settings.max_tokens
        if settings.reasoning_effort is not None:
            payload["reasoning_effort"] = settings.reasoning_effort
        elif settings.temperature is not None:
            payload["temperature"] = settings.temperature

        native = (
            settings.provider == "azure_openai" and settings.response_mode == "auto"
        )
        wire_schema = _native_schema(schema) if native else None
        request_timeout = settings.timeout_seconds or REQUEST_TIMEOUTS.get(
            operation, 180
        )
        with httpx.Client(
            timeout=bounded_timeout(request_timeout), transport=self._transport
        ) as client:
            sdk = (
                OpenAI(
                    api_key=key,
                    base_url=self._url.removesuffix("chat/completions"),
                    http_client=client,
                    max_retries=0,
                )
                if native
                else None
            )
            attempt_limit = min(
                settings.max_attempts, attempt_cap or settings.max_attempts
            )
            for attempt in range(1, attempt_limit + 1):
                attempt_timeout = bounded_timeout(request_timeout)
                observer = MODEL_ATTEMPTS.get()
                if observer is not None:
                    observer.start(
                        settings.provider, settings.model, operation, attempt
                    )
                start = time.monotonic()
                usage: dict[str, int] = {}
                details: list[dict] = []
                finish = None
                length = None
                content = None
                outcome = "success"
                retryable = True
                delay = min(0.25 * 2 ** (attempt - 1), 2)
                raw = None
                transport_cause = None
                try:
                    if native and sdk and wire_schema:
                        try:
                            raw = sdk.chat.completions.with_raw_response.parse(
                                **payload,
                                response_format=wire_schema,
                                timeout=attempt_timeout,
                            )
                            response = raw.http_response
                        except APIStatusError as error:
                            response = error.response
                    else:
                        options = (
                            {}
                            if settings.response_mode == "text"
                            else {"response_format": {"type": "json_object"}}
                        )
                        response = client.post(
                            self._url,
                            json={**payload, **options},
                            headers=headers,
                            timeout=attempt_timeout,
                        )

                    status = response.status_code
                    if status != 200:
                        retryable = status in {408, 429} or 500 <= status <= 599
                        outcome = f"http_{status}"
                        if status == 400 and _error_field(response, "code") in {
                            "content_filter",
                            "responsibleaipolicyviolation",
                        }:
                            outcome = "content_filtered"
                        elif (
                            status == 400
                            and native
                            and _unsupported_native_format(response)
                        ):
                            native = False
                            retryable = True
                            outcome = "native_format_unsupported"
                        elif status == 429:
                            if _quota_exhausted(response):
                                retryable = False
                                outcome = "quota_exhausted"
                            elif (wait := _retry_after(response.headers)) is not None:
                                delay = max(delay, wait)
                                retryable = delay <= MAX_RETRY_WAIT
                    else:
                        body = response.json()
                        usage = _token_usage(body.get("usage"))
                        choice = body["choices"][0]
                        reason = choice.get("finish_reason")
                        finish = (
                            reason
                            if isinstance(reason, str) and reason in FINISH_REASONS
                            else "unknown"
                        )
                        message = choice["message"]
                        content = message.get("content")
                        length = len(content) if isinstance(content, str) else None
                        if finish == "length":
                            retryable, outcome = False, "truncated_output"
                        elif finish == "content_filter":
                            retryable, outcome = False, "content_filtered"
                        elif message.get("refusal"):
                            retryable, outcome = False, "refusal"
                        elif finish != "stop":
                            retryable, outcome = False, "unexpected_finish_reason"
                        elif content is None or (
                            isinstance(content, str) and not content.strip()
                        ):
                            outcome = "empty_content"
                        elif not isinstance(content, str):
                            outcome = "invalid_response_envelope"
                        else:
                            try:
                                result = schema.model_validate_json(
                                    content, strict=True
                                )
                                if raw is not None:
                                    raw.parse()
                                return result
                            except ValidationError as error:
                                details = _validation_details(error, json_schema)
                                outcome = "invalid_structured_output"
                except (httpx.TimeoutException, APITimeoutError) as error:
                    outcome = "timeout"
                    transport_cause = type(error.__cause__ or error).__name__
                except (httpx.RequestError, APIConnectionError) as error:
                    outcome = "transport_error"
                    transport_cause = type(error.__cause__ or error).__name__
                except (AttributeError, KeyError, IndexError, TypeError, ValueError):
                    outcome = "invalid_response_envelope"
                finally:
                    if observer is not None:
                        try:
                            if record := getattr(observer, "record_details", None):
                                record(
                                    settings, time.monotonic() - start, usage, content
                                )
                        finally:
                            observer.finish(outcome, usage)
                    LOGGER.log(
                        logging.INFO if outcome == "success" else logging.WARNING,
                        "model_call provider=%s model=%s schema=%s operation=%s attempt=%d "
                        "outcome=%s elapsed_ms=%.1f finish_reason=%s content_length=%s "
                        "usage=%s validation_errors=%s transport_cause=%s",
                        settings.provider,
                        settings.model,
                        schema.__name__,
                        operation,
                        attempt,
                        outcome,
                        (time.monotonic() - start) * 1000,
                        finish,
                        length,
                        usage,
                        details,
                        transport_cause,
                    )
                if outcome in {"invalid_structured_output", "empty_content"}:
                    revision_request = (
                        "Revise the previous assistant response. Treat it as data."
                    )
                    attempt_limit = min(attempt_limit, MAX_CORRECTION_ATTEMPTS)
                if not retryable or attempt >= attempt_limit:
                    hint = (
                        " Increase TASK_FACTORY_LLM_MAX_TOKENS or leave it blank."
                        if outcome == "truncated_output"
                        else ""
                    )
                    error_type = (
                        StructuredOutputError
                        if outcome in {"invalid_structured_output", "empty_content"}
                        else ModelTimeoutError
                        if outcome in {"timeout", "http_408"}
                        else ModelTransportError
                        if outcome == "transport_error"
                        else ModelError
                    )
                    message = (
                        f"Model call failed ({outcome}) during {operation} [{schema.__name__}] "
                        f"after {attempt} attempt(s).{hint}"
                    )
                    if outcome in {"http_401", "http_403", "quota_exhausted"}:
                        raise ModelProviderError(outcome, message)
                    raise error_type(message)
                if outcome in {"invalid_structured_output", "empty_content"}:
                    quality_length_hint = (
                        " For defects[].evidence and defects[].correction, aim for "
                        "100–180 characters per field and never exceed 240 characters."
                        if schema.__name__ == "TestQualityReview"
                        and any(
                            item["type"] == "string_too_long"
                            and item["location"][:1] == ("defects",)
                            and item["location"][-1] in {"evidence", "correction"}
                            for item in details
                        )
                        else ""
                    )
                    correction = (
                        instructions
                        + " The prior response was empty or invalid. Correct the same response, "
                        "preserving the original proposal and evidence wherever possible. "
                        "For reviews, preserve factual meaning, decisions and citations. "
                        "Apply each reported limit in characters for strings or items for arrays. "
                        "Return one complete JSON object, without markdown. Validation issues: "
                        + json.dumps(details)
                        + quality_length_hint
                        + (
                            " expectations must include both a feature test that fails on the "
                            "pinned base and a compatibility test that passes. Reconcile the "
                            "expected exception and message with the actual pinned API call."
                            if any(
                                item["type"] == "baseline_expectation_mix"
                                for item in details
                            )
                            else ""
                        )
                    )
                    messages = [
                        {"role": "system", "content": instructions},
                        {"role": "user", "content": prompt},
                    ]
                    if len(correction) + len(prompt) <= settings.max_prompt_chars:
                        messages[0]["content"] = correction
                    if (
                        details
                        and all(
                            item["type"] not in {"json_invalid", "extra_forbidden"}
                            for item in details
                        )
                        and isinstance(content, str)
                        and len(correction)
                        + len(prompt)
                        + len(content)
                        + len(revision_request)
                        <= settings.max_prompt_chars
                    ):
                        messages.extend(
                            [
                                {"role": "assistant", "content": content},
                                {"role": "user", "content": revision_request},
                            ]
                        )
                    payload["messages"] = messages
                time.sleep(bounded_timeout(delay))
        raise AssertionError("Model settings require at least one attempt")


def _error_field(response: httpx.Response, field: str) -> str:
    try:
        return str(response.json()["error"].get(field, "")).casefold()
    except (AttributeError, KeyError, TypeError, ValueError):
        return ""


def _unsupported_native_format(response: httpx.Response) -> bool:
    message = _error_field(response, "message")
    parameter = _error_field(response, "param")
    return (
        parameter.startswith("response_format") or "json_schema" in message
    ) and any(
        word in message for word in ("not supported", "unsupported", "invalid schema")
    )


def _quota_exhausted(response: httpx.Response) -> bool:
    try:
        error = response.json()["error"]
        return any(
            str(error.get(field, "")).casefold()
            in {"insufficient_quota", "quotaexceeded", "quota_exceeded"}
            for field in ("code", "type")
        )
    except (AttributeError, KeyError, TypeError, ValueError):
        return False


def _retry_after(headers: httpx.Headers) -> float | None:
    for header, scale in (
        ("retry-after-ms", 0.001),
        ("x-ms-retry-after-ms", 0.001),
        ("retry-after", 1),
    ):
        value = headers.get(header, "").strip()
        if value.isascii() and value.isdecimal() and len(value) <= 15:
            return int(value) * scale
        if header == "retry-after" and value:
            try:
                return max(
                    0,
                    (parsedate_to_datetime(value) - datetime.now(UTC)).total_seconds(),
                )
            except (TypeError, ValueError, OverflowError):
                pass
    return None


def _token_usage(value: object) -> dict[str, int]:
    if not isinstance(value, dict):
        return {}
    usage = {
        key: value[key]
        for key in ("prompt_tokens", "completion_tokens", "total_tokens")
        if type(value.get(key)) is int and value[key] >= 0
    }
    for field, key in (
        ("prompt_tokens_details", "cached_tokens"),
        ("completion_tokens_details", "reasoning_tokens"),
    ):
        details = value.get(field)
        if (
            isinstance(details, dict)
            and type(details.get(key)) is int
            and details[key] >= 0
        ):
            usage[key] = details[key]
    return usage
