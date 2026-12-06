"""Route structured calls by operation using validated, local profiles."""

import hashlib
import json
import os
import re
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel, ConfigDict, ValidationError

from task_factory.llm import (
    REQUEST_TIMEOUTS,
    ChatModel,
    ModelError,
    ModelSettings,
    StructuredModel,
    StructuredOutputError,
    operation_for,
)


class Route(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    primary: str
    on_invalid_output: str | None = None


@dataclass(frozen=True)
class ModelRouter:
    default: ChatModel
    profiles: Mapping[str, ChatModel]
    routes: Mapping[str, Route]

    def settings_for(self, operation: str) -> ModelSettings:
        route = self.routes.get(operation)
        return self.profiles[route.primary].settings if route else self.default.settings

    def complete[T: BaseModel](self, prompt: str, schema: type[T]) -> T:
        operation = operation_for(schema)
        route = self.routes.get(operation)
        primary = self.profiles[route.primary] if route else self.default
        try:
            return primary.complete(prompt, schema)
        except StructuredOutputError:
            if not route or not route.on_invalid_output:
                raise
            alternate = self.profiles[route.on_invalid_output]
            # One escalation request. It still uses the same observer and budget.
            return alternate.complete(prompt, schema, attempt_cap=1)

    def fingerprint(self) -> str:
        data = {
            "default": self.default.settings.model_dump(),
            "profiles": {
                name: model.settings.model_dump()
                for name, model in self.profiles.items()
            },
            "routes": {
                operation: route.model_dump()
                for operation, route in self.routes.items()
            },
        }
        return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def settings_for(model: StructuredModel, operation: str) -> ModelSettings | None:
    if isinstance(model, ModelRouter):
        return model.settings_for(operation)
    if isinstance(model, ChatModel):
        return model.settings
    return None


def load_model(
    config: Path, *, environ: Mapping[str, str] | None = None
) -> ChatModel | ModelRouter:
    env = os.environ if environ is None else environ
    try:
        raw = tomllib.loads(config.read_text(encoding="utf-8"))
        raw_profiles = raw.get("model_profiles", {})
        raw_routes = raw.get("model_routes", {})
        if override_path := env.get("TASK_FACTORY_MODEL_ROUTING_FILE"):
            routing = tomllib.loads(Path(override_path).read_text(encoding="utf-8"))
            if routing.keys() - {"model_profiles", "model_routes"}:
                raise ValueError
            raw_profiles = routing.get("model_profiles", {})
            raw_routes = routing.get("model_routes", {})
        if not isinstance(raw_routes, dict) or not isinstance(raw_profiles, dict):
            raise ValueError
        base = ModelSettings.load(config, environ=env)
        if not raw_routes and not raw_profiles:
            return ChatModel(base)
        profiles = {}
        for name, override in raw_profiles.items():
            if (
                not re.fullmatch(r"[a-z][a-z0-9_]*", name)
                or not isinstance(override, dict)
                or "api_key" in override
            ):
                raise ValueError
            prefix = f"TASK_FACTORY_PROFILE_{name.upper()}_"
            values = base.model_dump()
            values.update(override)
            for field in ModelSettings.model_fields.keys() - {"api_key"}:
                raw_value = env.get(prefix + field.upper())
                if raw_value is None:
                    continue
                if not raw_value.strip() and field in {
                    "temperature",
                    "max_tokens",
                    "timeout_seconds",
                    "reasoning_effort",
                }:
                    values[field] = None
                else:
                    values[field] = raw_value.strip()
            provider = values.get("provider")
            provider_key = (
                "AZURE_OPENAI_API_KEY"
                if provider == "azure_openai"
                else f"{str(provider).upper()}_API_KEY"
            )
            key = env.get(prefix + "API_KEY") or (
                base.api_key.get_secret_value()
                if provider == base.provider
                else env.get(provider_key)
            )
            profiles[name] = ChatModel(
                ModelSettings.model_validate(values | {"api_key": key})
            )
        routes = {}
        for operation, value in raw_routes.items():
            if operation not in REQUEST_TIMEOUTS:
                raise ValueError
            route = Route.model_validate(
                {"primary": value} if isinstance(value, str) else value
            )
            if route.primary not in profiles or (
                route.on_invalid_output is not None
                and (
                    route.on_invalid_output not in profiles
                    or route.on_invalid_output == route.primary
                )
            ):
                raise ValueError
            routes[operation] = route
        return ModelRouter(ChatModel(base), profiles, routes)
    except (OSError, ValueError, TypeError, ValidationError):
        raise ModelError(
            "Invalid model profile or operation routing configuration"
        ) from None
