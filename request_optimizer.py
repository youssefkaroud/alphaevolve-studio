#!/usr/bin/env python3
"""Offline, conservative request-context preview for AlphaEvolve Studio.

Only the explicitly editable ``context`` field is compacted. Objective,
contract, program/protected code, and evaluator fields are copied unchanged.
The estimate is a heuristic, not a provider tokenizer or a promise of savings.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from typing import Any

MAX_INPUT_BYTES = 1_500_000
MAX_FIELD_BYTES = 750_000
FIELDS = ("objective", "taskContract", "protectedCode", "evaluator", "context")
PROTECTED_FIELDS = ("objective", "taskContract", "protectedCode", "evaluator")
from studio_aspects.credentials import (  # noqa: E402
    CREDENTIAL_TEXT_RE as _CREDENTIAL_LIKE_TEXT,
    compact_key as _normalized_key,
)

# Unknown top-level/nested preview fields (including shell/command) are
# separately rejected by preview_request's allowlist below.
FORBIDDEN_KEYS = {
    "apikey",
    "api_key",
    "apitoken",
    "api_token",
    "accesstoken",
    "access_token",
    "geminiapikey",
    "gemini_api_key",
    "openaiapikey",
    "openai_api_key",
    "anthropicapikey",
    "anthropic_api_key",
    "credentials",
    "secret",
    "clientsecret",
    "client_secret",
    "password",
    "authorization",
}


def _scan_for_forbidden_keys(value: Any, location: str = "request") -> None:
    if isinstance(value, dict):
        for key, child in value.items():
            if not isinstance(key, str):
                raise ValueError(f"JSON object keys must be strings ({location}).")
            normalized = _normalized_key(key)
            if normalized in {_normalized_key(item) for item in FORBIDDEN_KEYS}:
                raise ValueError("Credential fields are not accepted by the local request-preview API.")
            _scan_for_forbidden_keys(child, f"{location}.{key}")
    elif isinstance(value, list):
        for index, child in enumerate(value):
            _scan_for_forbidden_keys(child, f"{location}[{index}]")
    elif isinstance(value, str) and _CREDENTIAL_LIKE_TEXT.search(value):
        raise ValueError("Credential-like text is not accepted by the local request-preview API.")


def compact_context(text: str) -> tuple[str, list[str]]:
    """Remove exact duplicate paragraphs, retaining the first occurrence.

    This deliberately avoids summarization, paraphrasing, fuzzy matching, and
    edits to any protected field. Duplicate matching is case-sensitive and
    ignores only leading/trailing whitespace around a paragraph.
    """
    if not isinstance(text, str):
        raise TypeError("context must be text")
    if not text:
        return text, []

    paragraphs = re.split(r"(?:\r?\n[ \t]*){2,}", text)
    seen: set[str] = set()
    kept: list[str] = []
    removed: list[str] = []
    for paragraph in paragraphs:
        canonical = paragraph.strip()
        if canonical and canonical in seen:
            removed.append(paragraph)
            continue
        if canonical:
            seen.add(canonical)
        kept.append(paragraph)

    if not removed:
        return text, []
    return "\n\n".join(kept), removed


def _rough_tokens(byte_count: int) -> int:
    return (byte_count + 3) // 4


def preview_request(payload: Any) -> dict[str, Any]:
    """Return a side-by-side preview without modifying input or task files."""
    if not isinstance(payload, dict):
        raise ValueError("Request must be a JSON object.")
    _scan_for_forbidden_keys(payload)

    unknown = sorted(set(payload) - set(FIELDS))
    if unknown:
        raise ValueError("Unknown request field(s): " + ", ".join(str(item) for item in unknown))

    values: dict[str, str] = {}
    for field in FIELDS:
        value = payload.get(field, "")
        if not isinstance(value, str):
            raise ValueError(f"{field} must be a string.")
        if len(value.encode("utf-8")) > MAX_FIELD_BYTES:
            raise ValueError(f"{field} exceeds the {MAX_FIELD_BYTES}-byte limit.")
        values[field] = value

    original_context = values["context"]
    compacted_context, removed_blocks = compact_context(original_context)
    compacted_values = dict(values)
    compacted_values["context"] = compacted_context

    original_bytes = sum(len(values[field].encode("utf-8")) for field in FIELDS)
    compacted_bytes = sum(len(compacted_values[field].encode("utf-8")) for field in FIELDS)
    original_tokens = _rough_tokens(original_bytes)
    compacted_tokens = _rough_tokens(compacted_bytes)
    token_savings = max(0, original_tokens - compacted_tokens)
    byte_savings = max(0, original_bytes - compacted_bytes)
    original_context_bytes = len(original_context.encode("utf-8"))
    compacted_context_bytes = len(compacted_context.encode("utf-8"))

    protected_hashes = {
        field: hashlib.sha256(values[field].encode("utf-8")).hexdigest()
        for field in PROTECTED_FIELDS
    }
    return {
        "originalContext": original_context,
        "compactedContext": compacted_context,
        "removedBlocks": removed_blocks,
        "protectedFieldsUnchanged": all(
            values[field] == compacted_values[field] for field in PROTECTED_FIELDS
        ),
        "protectedFieldSha256": protected_hashes,
        "metrics": {
            "originalUtf8Bytes": original_bytes,
            "compactedUtf8Bytes": compacted_bytes,
            "estimatedTokensBefore": original_tokens,
            "estimatedTokensAfter": compacted_tokens,
            "estimatedTokenSavings": token_savings,
            "estimatedReductionPercent": round(100 * token_savings / original_tokens, 1)
            if original_tokens
            else 0.0,
            "contextBytesBefore": original_context_bytes,
            "contextBytesAfter": compacted_context_bytes,
            "duplicateBlocksRemoved": len(removed_blocks),
            "estimator": "Approximate UTF-8 bytes divided by four; not a provider tokenizer.",
            "scopeNote": (
                "Counts the supplied fields only. AlphaEvolve's prompt template and sampled prior programs add overhead."
            ),
        },
        "fallback": {
            "available": True,
            "mode": "original-request",
            "note": "The original context is returned unchanged and remains the default unless compacted context is explicitly selected.",
        },
        "providerCallsMade": False,
        "taskFilesWritten": False,
    }


def _read_stdin_json() -> Any:
    raw = sys.stdin.buffer.read(MAX_INPUT_BYTES + 1)
    if len(raw) > MAX_INPUT_BYTES:
        raise ValueError(f"Request body exceeds the {MAX_INPUT_BYTES}-byte limit.")
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("Input must be valid UTF-8 JSON.") from exc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--stdin-json",
        action="store_true",
        help="Read one JSON request from stdin and write a JSON preview to stdout.",
    )
    args = parser.parse_args(argv)
    if not args.stdin_json:
        parser.error("Use --stdin-json; the preview is offline and does not read files or call a provider.")

    try:
        result = preview_request(_read_stdin_json())
    except (ValueError, TypeError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
