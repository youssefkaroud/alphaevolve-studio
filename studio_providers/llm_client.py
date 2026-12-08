"""Provider-agnostic drop-in for upstream ``components/llm_client.py``.

AlphaEvolve's runner imports ``GenAILLMClient`` and calls
``generate(prompt, model_name=None, system_instruction=None)`` through a
``BaseLLMClient``. Studio copies this file into the temporary ``src/components``
directory so the same upstream loop can talk to Gemini, any OpenAI-compatible
endpoint, Anthropic's Messages API, or a self-hosted loopback server.

Configuration arrives only through environment variables that
``studio_providers.ProviderConfig`` writes:

- ``STUDIO_PROVIDER`` / ``STUDIO_PROVIDER_KIND`` / ``STUDIO_MODEL``
- ``STUDIO_MODEL_API_KEY_ENV`` (the *name* of the variable; never a value)
- ``STUDIO_BASE_URL`` (http/https; loopback only for the custom provider)
- ``STUDIO_MODEL_API_KEY`` (resolved by the runner from the selected variable)

No key is written to a prompt, log line, or exception message. HTTP traffic
uses stdlib ``urllib`` only.
"""

from __future__ import annotations

import asyncio
import json
import math
import os
import random
import time
import urllib.error
import urllib.request
from typing import Any, Sequence

try:  # Upstream module is optional: this adapter still runs without it.
    from components.exceptions import LLMInferenceError  # type: ignore
except Exception:  # pragma: no cover - used only inside the upstream tree
    class LLMInferenceError(RuntimeError):  # type: ignore[no-redef]
        """Fallback used when the upstream exception class is unavailable."""


DEFAULT_MODEL = os.environ.get("STUDIO_MODEL", "gemini-3.5-flash-lite")
REQUEST_TIMEOUT_SECONDS = 120
MAX_RESPONSE_BYTES = 4 * 1024 * 1024
MAX_ATTEMPTS = 2
KEY_ENV_FALLBACKS = (
    "STUDIO_MODEL_API_KEY",
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
)


def _provider_kind() -> str:
    return os.environ.get("STUDIO_PROVIDER_KIND", "gemini").strip().lower()


def _base_url() -> str | None:
    value = os.environ.get("STUDIO_BASE_URL")
    return value.strip().rstrip("/") if value else None


def _selected_key_env() -> str | None:
    value = os.environ.get("STUDIO_MODEL_API_KEY_ENV")
    return value if value and value.replace("_", "").isalnum() else None


def _resolve_key(explicit: str | None) -> str | None:
    if explicit:
        return explicit
    selected = _selected_key_env()
    if selected and os.environ.get(selected):
        return os.environ[selected]
    if os.environ.get("STUDIO_MODEL_API_KEY"):
        return os.environ["STUDIO_MODEL_API_KEY"]
    if _provider_kind() == "gemini":
        for name in ("GEMINI_API_KEY", "GOOGLE_API_KEY"):
            if os.environ.get(name):
                return os.environ[name]
        return None
    return None


def _model_weights() -> Sequence[tuple[str, float]]:
    raw = os.environ.get("STUDIO_MODEL_WEIGHTS")
    if raw:
        try:
            parsed = json.loads(raw)
            weights = [(str(model), float(weight)) for model, weight in parsed]
        except (TypeError, ValueError, json.JSONDecodeError):
            weights = []
        else:
            if weights and all(weight > 0 for _, weight in weights):
                return weights
    return ((os.environ.get("STUDIO_MODEL") or DEFAULT_MODEL, 1.0),)


def _quote_log_text(text: str, limit: int = 220) -> str:
    """Short redacted excerpt for diagnostics (never includes headers or keys)."""
    from studio_aspects.credentials import redact_text  # local import: standalone copy

    collapsed = " ".join(redact_text(text).split())
    return collapsed[:limit]


class StudioProviderLLMClient:
    """OpenAI-compatible Chat Completions client over stdlib urllib."""

    def __init__(
        self,
        api_key: str | None = None,
        model_weights: Sequence[tuple[str, float]] = (),
        *,
        base_url: str | None = None,
    ) -> None:
        self._api_key = _resolve_key(api_key)
        self._model_weights = tuple(model_weights) or tuple(_model_weights())
        self._base_url = (base_url or _base_url() or "").rstrip("/")
        if not self._base_url:
            raise ValueError("STUDIO_BASE_URL is required for an OpenAI-compatible provider.")
        self._state: dict[str, Any] = {}

    # -- BaseLLMClient surface ----------------------------------------------
    def get_state(self) -> dict[str, Any]:
        return dict(self._state)

    def set_state(self, state: dict[str, Any]) -> None:
        self._state = dict(state)

    def generate(
        self,
        prompt: Any,
        model_name: str | None = None,
        system_instruction: str | None = None,
    ) -> str:
        models, weights = zip(*self._model_weights)
        chosen = model_name or random.choices(models, weights=weights, k=1)[0]
        messages: list[dict[str, str]] = []
        if system_instruction:
            messages.append({"role": "system", "content": str(system_instruction)})
        messages.append({"role": "user", "content": "\n".join(prompt) if not isinstance(prompt, str) else prompt})
        payload = json.dumps(
            {"model": chosen, "messages": messages, "temperature": 0.7},
            ensure_ascii=False,
        ).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        body = self._post("/chat/completions", payload, headers)
        try:
            return body["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise LLMInferenceError(
                "OpenAI-compatible response was missing choices[0].message.content."
            ) from exc

    async def generate_async(
        self,
        prompt: Any,
        model_name: str | None = None,
        system_instruction: str | None = None,
    ) -> str:
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(
            None, lambda: self.generate(prompt, model_name, system_instruction)
        )

    # -- HTTP ----------------------------------------------------------------
    def _post(self, path: str, payload: bytes, headers: dict[str, str]) -> Any:
        url = f"{self._base_url}{path}"
        last_error: Exception | None = None
        for attempt in range(MAX_ATTEMPTS):
            request = urllib.request.Request(url, data=payload, headers=headers, method="POST")
            try:
                with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
                    raw = response.read(MAX_RESPONSE_BYTES + 1)
                if len(raw) > MAX_RESPONSE_BYTES:
                    raise LLMInferenceError("Provider response exceeded the local size limit.")
                try:
                    return json.loads(raw.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    raise LLMInferenceError("Provider response was not valid UTF-8 JSON.") from exc
            except urllib.error.HTTPError as exc:
                detail = ""
                try:
                    detail = exc.read(4096).decode("utf-8", "replace")
                except Exception:
                    detail = ""
                last_error = LLMInferenceError(
                    f"Provider HTTP {exc.code}: {_quote_log_text(detail)}"
                )
                if exc.code < 500 and exc.code != 429:
                    break
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                last_error = LLMInferenceError(f"Provider transport error: {type(exc).__name__}")
            if attempt + 1 < MAX_ATTEMPTS:
                time.sleep(1.5 * (attempt + 1))
        raise last_error or LLMInferenceError("Provider call failed.")


class StudioAnthropicLLMClient(StudioProviderLLMClient):
    """Anthropic Messages API variant sharing the same call surface."""

    def generate(
        self,
        prompt: Any,
        model_name: str | None = None,
        system_instruction: str | None = None,
    ) -> str:
        from studio_aspects.credentials import redact_text  # local: standalone copy

        models, weights = zip(*self._model_weights)
        chosen = model_name or random.choices(models, weights=weights, k=1)[0]
        payload_body: dict[str, Any] = {
            "model": chosen,
            "max_tokens": 8192,
            "messages": [
                {
                    "role": "user",
                    "content": "\n".join(prompt) if not isinstance(prompt, str) else prompt,
                }
            ],
        }
        if system_instruction:
            payload_body["system"] = str(system_instruction)
        headers = {
            "Content-Type": "application/json",
            "anthropic-version": "2023-06-01",
        }
        if self._api_key:
            headers["x-api-key"] = self._api_key
        base = self._base_url or "https://api.anthropic.com/v1"
        url = f"{base}/messages"
        request = urllib.request.Request(
            url,
            data=json.dumps(payload_body, ensure_ascii=False).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
                raw = response.read(MAX_RESPONSE_BYTES + 1)
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                detail = exc.read(4096).decode("utf-8", "replace")
            except Exception:
                detail = ""
            raise LLMInferenceError(
                f"Provider HTTP {exc.code}: {_quote_log_text(detail)}"
            ) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise LLMInferenceError(f"Provider transport error: {type(exc).__name__}") from exc
        if len(raw) > MAX_RESPONSE_BYTES:
            raise LLMInferenceError("Provider response exceeded the local size limit.")
        try:
            body = json.loads(raw.decode("utf-8"))
            blocks = body["content"]
            return "".join(
                block.get("text", "") for block in blocks if block.get("type") == "text"
            )
        except (UnicodeDecodeError, json.JSONDecodeError, KeyError, TypeError) as exc:
            del redact_text
            raise LLMInferenceError("Anthropic response was missing text content.") from exc


class GenAILLMClient(StudioProviderLLMClient):
    """Gemini default: keeps the upstream class name and weights surface.

    The official ``google-genai`` SDK is used when the provider kind is Gemini
    and the SDK is importable; otherwise the adapter falls back to the REST
    ``generateContent`` endpoint so a dry environment still fails closed with a
    clear, key-free error.
    """

    def __init__(
        self,
        api_key: str | None = None,
        model_weights: Sequence[tuple[str, float]] = (),
        *,
        base_url: str | None = None,
    ) -> None:
        super().__init__(api_key=api_key, model_weights=model_weights, base_url=base_url or
                         os.environ.get("STUDIO_BASE_URL") or "https://generativelanguage.googleapis.com/v1beta")
        self._client: Any = None

    def _sdk(self) -> Any:
        if self._client is None:
            try:
                from google import genai  # type: ignore
            except ImportError:
                return None
            if not self._api_key:
                raise ValueError("GEMINI_API_KEY is absent from the environment.")
            self._client = genai.Client(api_key=self._api_key)
        return self._client

    def generate(
        self,
        prompt: Any,
        model_name: str | None = None,
        system_instruction: str | None = None,
    ) -> str:
        models, weights = zip(*self._model_weights)
        chosen = model_name or random.choices(models, weights=weights, k=1)[0]
        text = "\n".join(prompt) if not isinstance(prompt, str) else prompt
        client = self._sdk()
        if client is not None:
            try:
                from google.genai import types as genai_types  # type: ignore

                config = (
                    genai_types.GenerateContentConfig(system_instruction=system_instruction)
                    if system_instruction
                    else None
                )
                response = client.models.generate_content(
                    model=chosen, contents=text, config=config
                )
                return response.text
            except Exception as exc:  # keep the upstream exception surface
                if not isinstance(exc, ValueError):
                    raise LLMInferenceError(f"Gemini SDK call failed: {type(exc).__name__}") from exc
                raise
        # SDK absent: REST fallback (explicitly key-gated, never logs the key).
        if not self._api_key:
            raise ValueError("GEMINI_API_KEY is absent from the environment.")
        payload: dict[str, Any] = {"contents": [{"role": "user", "parts": [{"text": text}]}]}
        if system_instruction:
            payload["systemInstruction"] = {"parts": [{"text": str(system_instruction)}]}
        url = f"{self._base_url}/models/{chosen}:generateContent"
        request = urllib.request.Request(
            url,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json", "x-goog-api-key": self._api_key},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
                raw = response.read(MAX_RESPONSE_BYTES + 1)
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                detail = exc.read(4096).decode("utf-8", "replace")
            except Exception:
                detail = ""
            raise LLMInferenceError(
                f"Gemini HTTP {exc.code}: {_quote_log_text(detail)}"
            ) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise LLMInferenceError(f"Gemini transport error: {type(exc).__name__}") from exc
        if len(raw) > MAX_RESPONSE_BYTES:
            raise LLMInferenceError("Gemini response exceeded the local size limit.")
        try:
            body = json.loads(raw.decode("utf-8"))
            return body["candidates"][0]["content"]["parts"][0]["text"]
        except (UnicodeDecodeError, json.JSONDecodeError, KeyError, IndexError, TypeError) as exc:
            raise LLMInferenceError("Gemini response was missing candidate text.") from exc


def build_client(
    api_key: str | None = None,
    model_weights: Sequence[tuple[str, float]] = (),
) -> Any:
    """Factory used by the copied adapter module (keeps upstream imports working)."""
    kind = _provider_kind()
    if kind == "anthropic":
        return StudioAnthropicLLMClient(api_key=api_key, model_weights=model_weights)
    if kind == "openai_compatible":
        return StudioProviderLLMClient(api_key=api_key, model_weights=model_weights)
    return GenAILLMClient(api_key=api_key, model_weights=model_weights)


def safe_number(value: Any) -> float:
    """Small helper used by copied tests: reject non-finite provider numbers."""
    number = float(value)
    if not math.isfinite(number):
        raise LLMInferenceError("Provider returned a non-finite number.")
    return number
