"""Validated provider selection: kind, model slug, base URL, and key env name.

Only *names* of environment variables are accepted. A configuration object can
never carry a secret value, so it is safe to print, log, or embed in a task
manifest. URLs are restricted to http/https, and loopback endpoints are allowed
only for the custom provider so a local model server can be used without
weakening any cloud boundary.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Any
from urllib.parse import urlsplit

PROVIDERS: dict[str, dict[str, Any]] = {
    "gemini": {
        "kind": "gemini",
        "label": "Google Gemini (default)",
        "defaultModel": "gemini-3.5-flash-lite",
        "defaultKeyEnv": "GEMINI_API_KEY",
        "defaultBaseUrl": None,
        "loopbackAllowed": False,
        "wire": "google-genai",
    },
    "openai": {
        "kind": "openai_compatible",
        "label": "OpenAI Chat Completions",
        "defaultModel": "gpt-4o-mini",
        "defaultKeyEnv": "OPENAI_API_KEY",
        "defaultBaseUrl": "https://api.openai.com/v1",
        "loopbackAllowed": False,
        "wire": "chat-completions",
    },
    "generic-openai": {
        "kind": "openai_compatible",
        "label": "Any OpenAI-compatible endpoint",
        "defaultModel": "default",
        "defaultKeyEnv": "STUDIO_MODEL_API_KEY",
        "defaultBaseUrl": "https://api.openai.com/v1",
        "loopbackAllowed": False,
        "wire": "chat-completions",
    },
    "anthropic": {
        "kind": "anthropic",
        "label": "Anthropic Messages API",
        "defaultModel": "claude-3-5-haiku-latest",
        "defaultKeyEnv": "ANTHROPIC_API_KEY",
        "defaultBaseUrl": "https://api.anthropic.com/v1",
        "loopbackAllowed": False,
        "wire": "messages",
    },
    "custom": {
        "kind": "openai_compatible",
        "label": "Self-hosted or loopback model server",
        "defaultModel": "local-model",
        "defaultKeyEnv": "STUDIO_MODEL_API_KEY",
        "defaultBaseUrl": "http://127.0.0.1:8080/v1",
        "loopbackAllowed": True,
        "wire": "chat-completions",
    },
}

PROVIDER_KINDS = tuple(PROVIDERS)
DEFAULT_PROVIDER = "gemini"
DEFAULT_KEY_ENV = PROVIDERS[DEFAULT_PROVIDER]["defaultKeyEnv"]
DEFAULT_MODEL = PROVIDERS[DEFAULT_PROVIDER]["defaultModel"]
DEFAULT_BASE_URLS = {name: spec["defaultBaseUrl"] for name, spec in PROVIDERS.items()}

_MODEL_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@-]{0,127}", re.ASCII)
_ENV_RE = re.compile(r"[A-Z_][A-Z0-9_]{1,63}", re.ASCII)
_PROVIDER_SLUG_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,63}", re.ASCII)
_RESERVED_PATH = frozenset({"council", "ledger", "tasks", "local_studio", "services", "tests"})


class ProviderConfigError(ValueError):
    """Raised for a provider configuration Studio will not accept."""


def _normalize_base_url(raw: str, *, loopback_allowed: bool) -> str:
    if not isinstance(raw, str) or not raw.strip():
        raise ProviderConfigError("base URL must be a non-empty http(s) URL.")
    text = raw.strip().rstrip("/")
    if any(char in text for char in " \t\r\n\"'<>\\"):
        raise ProviderConfigError("base URL contains characters Studio does not accept.")
    parts = urlsplit(text)
    if parts.scheme not in ("http", "https"):
        raise ProviderConfigError("base URL must use http or https.")
    if parts.username or parts.password:
        raise ProviderConfigError("base URL must not embed credentials.")
    if not parts.hostname:
        raise ProviderConfigError("base URL must name a host.")
    host = parts.hostname.lower()
    loopback = host in ("127.0.0.1", "localhost", "::1") or host.endswith(".localhost")
    if loopback and not loopback_allowed:
        raise ProviderConfigError(
            "loopback base URLs are allowed only for the 'custom' provider; "
            "use --provider custom for a local model server."
        )
    return text


@dataclass(frozen=True)
class ProviderConfig:
    """Provider selection with no secret material (env var name only).

    ``model`` and ``api_key_env`` default to the selected provider's documented
    values; explicit overrides are validated below. No field can carry a secret
    value, so the object is safe to print, log, or embed in a manifest.
    """

    provider: str = DEFAULT_PROVIDER
    model: str | None = None
    api_key_env: str | None = None
    base_url: str | None = None

    def __post_init__(self) -> None:
        if self.provider not in PROVIDERS:
            raise ProviderConfigError(
                f"Unknown provider {self.provider!r}; choose one of {', '.join(PROVIDERS)}."
            )
        spec = PROVIDERS[self.provider]
        if self.model is None:
            object.__setattr__(self, "model", spec["defaultModel"])
        if self.api_key_env is None:
            object.__setattr__(self, "api_key_env", spec["defaultKeyEnv"])
        if not isinstance(self.model, str) or not _MODEL_RE.fullmatch(self.model):
            raise ProviderConfigError(
                "model must be 1-128 characters of letters, digits, and . _ - / : @"
            )
        if not isinstance(self.api_key_env, str) or not _ENV_RE.fullmatch(self.api_key_env):
            raise ProviderConfigError(
                "api key environment variable must match [A-Z_][A-Z0-9_]{1,63}"
            )
        if self.base_url is not None:
            normalized = _normalize_base_url(self.base_url, loopback_allowed=bool(spec["loopbackAllowed"]))
            object.__setattr__(self, "base_url", normalized)

    # -- derived -------------------------------------------------------------
    @property
    def kind(self) -> str:
        return PROVIDERS[self.provider]["kind"]

    @property
    def label(self) -> str:
        return PROVIDERS[self.provider]["label"]

    @property
    def wire(self) -> str:
        return PROVIDERS[self.provider]["wire"]

    @property
    def effective_base_url(self) -> str | None:
        return self.base_url or PROVIDERS[self.provider]["defaultBaseUrl"]

    @property
    def client_module(self) -> str:
        return "studio_llm_client"

    @property
    def runner_module_name(self) -> str:
        """Module name upstream `configuration.py` expects for the LLM client."""
        return "GenAILLMClient" if self.kind == "gemini" else "StudioProviderLLMClient"

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "label": self.label,
            "providerKind": self.kind,
            "wireProtocol": self.wire,
            "model": self.model,
            "apiKeyEnv": self.api_key_env,
            "baseUrl": self.effective_base_url,
            "adapterModule": self.client_module,
            "adapterClass": self.runner_module_name,
            "secretIncluded": False,
            "note": "Only the environment-variable name is stored; Studio never reads or echoes its value here.",
        }

    def with_overrides(
        self,
        *,
        provider: str | None = None,
        model: str | None = None,
        api_key_env: str | None = None,
        base_url: str | None = None,
    ) -> ProviderConfig:
        target = provider or self.provider
        if target != self.provider:
            spec = PROVIDERS.get(target)
            if spec is None:
                raise ProviderConfigError(
                    f"Unknown provider {target!r}; choose one of {', '.join(PROVIDERS)}."
                )
            return ProviderConfig(
                provider=target,
                model=model or spec["defaultModel"],
                api_key_env=api_key_env or spec["defaultKeyEnv"],
                base_url=base_url,
            )
        return replace(
            self,
            model=model or self.model,
            api_key_env=api_key_env or self.api_key_env,
            base_url=base_url if base_url is not None else self.base_url,
        )

    # -- runner plumbing -----------------------------------------------------
    def environment_overrides(self, key_value: str | None = None) -> dict[str, str]:
        """Environment for the child runner: scrubbed map plus provider selection.

        The scrubbing itself is done by ``studio_aspects.credentials``; this
        method only adds non-secret provider selection variables and, when the
        caller already resolved a key from the selected variable, that single
        value under ``STUDIO_MODEL_API_KEY``.
        """
        # __post_init__ has replaced a missing model or key variable with the
        # provider's default, so neither is empty here.
        values: dict[str, str] = {
            "STUDIO_PROVIDER": self.provider,
            "STUDIO_PROVIDER_KIND": self.kind,
            "STUDIO_MODEL": self.model or "",
            "STUDIO_MODEL_API_KEY_ENV": self.api_key_env or "",
        }
        base_url = self.effective_base_url
        if base_url:
            values["STUDIO_BASE_URL"] = base_url
        if key_value:
            values["STUDIO_MODEL_API_KEY"] = key_value
        return values


def provider_from_namespace(namespace: Any) -> ProviderConfig:
    """Build a config from an argparse namespace with optional provider flags."""
    provider = getattr(namespace, "provider", None) or DEFAULT_PROVIDER
    config = ProviderConfig(provider=provider)
    return config.with_overrides(
        model=getattr(namespace, "model", None),
        api_key_env=getattr(namespace, "api_key_env", None),
        base_url=getattr(namespace, "base_url", None),
    )


def provider_from_mapping(payload: Mapping[str, Any]) -> ProviderConfig:
    """Build a config from a mapping; unknown or secret-looking fields are rejected."""
    allowed = {"provider", "model", "apiKeyEnv", "baseUrl"}
    unknown = sorted(set(payload) - allowed)
    if unknown:
        raise ProviderConfigError(f"Unsupported provider field(s): {', '.join(unknown)}.")
    provider = payload.get("provider") or DEFAULT_PROVIDER
    config = ProviderConfig(provider=provider)
    return config.with_overrides(
        model=payload.get("model"),
        api_key_env=payload.get("apiKeyEnv"),
        base_url=payload.get("baseUrl"),
    )
