"""Provider-agnostic model configuration for Studio's runner.

Gemini stays the default and the local workbench never reads a credential:
the boundary only names which environment variable a live runner may use.
Provider secrets are resolved inside the child process, are never accepted in
REST/JSON payloads, and are scrubbed from the temporary runner environment
unless they belong to the selected provider.
"""

from __future__ import annotations

from .config import (
    DEFAULT_BASE_URLS,
    DEFAULT_KEY_ENV,
    DEFAULT_MODEL,
    DEFAULT_PROVIDER,
    PROVIDER_KINDS,
    ProviderConfig,
    ProviderConfigError,
    provider_from_namespace,
)

__all__ = [
    "DEFAULT_BASE_URLS",
    "DEFAULT_KEY_ENV",
    "DEFAULT_MODEL",
    "DEFAULT_PROVIDER",
    "PROVIDER_KINDS",
    "ProviderConfig",
    "ProviderConfigError",
    "provider_from_namespace",
]
