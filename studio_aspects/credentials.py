"""Single source of truth for credential names, token text, and env scrubbing.

Imported by ``studio_ledger.domain``, ``request_optimizer``, and the AOP
credential aspect so Python boundaries cannot drift apart. The Spring sidecar
``PayloadGuard`` mirrors the forbidden keys and the text patterns; the stdlib
Java workbench ``LocalStudioServer`` mirrors the credential environment names
and suffixes. Parity tests keep those sets aligned across languages. These are
precautionary known patterns, not a claim to detect every possible secret
encoding.
"""

from __future__ import annotations

import re
from collections.abc import Mapping

FORBIDDEN_KEYS: frozenset[str] = frozenset(
    {
        # Mirrored verbatim in PayloadGuard.java (parity tests assert string
        # presence). Keep both lists identical.
        "apikey",
        "api_key",
        "token",
        "accesstoken",
        "access_token",
        "secret",
        "clientsecret",
        "client_secret",
        "password",
        "authorization",
        "privatekey",
        "private_key",
        "servicekey",
        "service_key",
        "command",
        "shell",
        "cmd",
    }
)

_PROVIDER_ENV_PREFIX = (
    r"(?:GEMINI|GOOGLE|OPENAI|ANTHROPIC|SUPABASE|MISTRAL|GROQ|DEEPSEEK|COHERE|"
    r"OPENROUTER|TOGETHER|FIREWORKS|XAI|PERPLEXITY|CEREBRAS|SAMBANOVA|"
    r"HUGGINGFACE|HF|AZURE_OPENAI|STUDIO_MODEL)"
)

CREDENTIAL_TEXT_PATTERN_PARTS: tuple[str, ...] = (
    # Mirrored in PayloadGuard.CREDENTIAL_TEXT (parity test). The workbench's
    # LocalStudioServer.CREDENTIAL_LIKE_TEXT is a smaller Java-side pre-check.
    r"AIza[0-9A-Za-z_-]{20,}",
    r"sk-[0-9A-Za-z_-]{20,}",
    r"ghp_[0-9A-Za-z]{20,}",
    r"github_pat_[0-9A-Za-z_]{20,}",
    r"xox[baprs]-[0-9A-Za-z-]{10,}",
    r"AKIA[0-9A-Z]{16}",
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----",
    r"(?:GEMINI|GOOGLE|OPENAI|ANTHROPIC|SUPABASE)_API_KEY[ ]*[:=][ ]*[^ ,;\s]{8,}",
    r"postgres(?:ql)?://[^\s/:@]{1,128}:[^\s/@]{1,256}@",
)

CREDENTIAL_TEXT_RE = re.compile("|".join(CREDENTIAL_TEXT_PATTERN_PARTS), re.IGNORECASE)

# Ordered known provider credential variables. Names are public configuration
# metadata; values are never read by the workbench, REST bridge, or docs.
PROVIDER_KEY_ENV_VARS: tuple[str, ...] = (
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "MISTRAL_API_KEY",
    "GROQ_API_KEY",
    "DEEPSEEK_API_KEY",
    "COHERE_API_KEY",
    "OPENROUTER_API_KEY",
    "TOGETHER_API_KEY",
    "FIREWORKS_API_KEY",
    "XAI_API_KEY",
    "PERPLEXITY_API_KEY",
    "CEREBRAS_API_KEY",
    "SAMBANOVA_API_KEY",
    "AZURE_OPENAI_API_KEY",
    "HUGGINGFACEHUB_API_TOKEN",
    "STUDIO_MODEL_API_KEY",
)

CREDENTIAL_ENV_EXACT: frozenset[str] = frozenset(
    {
        *PROVIDER_KEY_ENV_VARS,
        "GOOGLE_APPLICATION_CREDENTIALS",
        "HF_TOKEN",
        "CO_API_KEY",
        "AWS_BEARER_TOKEN_BEDROCK",
        "SUPABASE_ANON_KEY",
        "SUPABASE_SERVICE_ROLE_KEY",
        "SPRING_DATASOURCE_PASSWORD",
        "SCORE_DATASOURCE_PASSWORD",
    }
)

CREDENTIAL_ENV_SUFFIXES: tuple[str, ...] = (
    "_API_KEY",
    "_API_TOKEN",
    "_ACCESS_TOKEN",
    "_AUTH_TOKEN",
    "_CLIENT_SECRET",
    "_SECRET_KEY",
    "_PRIVATE_KEY",
    "_SERVICE_ROLE_KEY",
    "_DATASOURCE_PASSWORD",
)


def normalized_key(value: str) -> str:
    """Normalize snake/camel/kebab field names for forbidden-key comparison."""
    snake = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", value).lower()
    return snake


def compact_key(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", value.casefold())


NORMALIZED_FORBIDDEN_KEYS: frozenset[str] = frozenset(
    {*FORBIDDEN_KEYS, *(compact_key(item) for item in FORBIDDEN_KEYS)}
)


def is_forbidden_key(key: object) -> bool:
    text = str(key)
    return (
        text.lower() in FORBIDDEN_KEYS
        or normalized_key(text) in FORBIDDEN_KEYS
        or compact_key(text) in NORMALIZED_FORBIDDEN_KEYS
    )


def is_credential_env_name(name: str) -> bool:
    upper = name.upper()
    return upper in CREDENTIAL_ENV_EXACT or upper.endswith(CREDENTIAL_ENV_SUFFIXES)


def scrub_environment(environment: Mapping[str, str]) -> dict[str, str]:
    """Return a copy without provider/database credentials or extra *_API_KEY vars."""
    return {key: value for key, value in environment.items() if not is_credential_env_name(key)}


def redact_text(text: str, *, replacement: str = "[redacted]") -> str:
    """Best-effort redaction for short upstream error excerpts (never log headers)."""
    return CREDENTIAL_TEXT_RE.sub(replacement, text)
