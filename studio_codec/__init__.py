"""Wire-format codecs for Studio: canonical JSON, TOON v4.4, and XML backbone.

Every public function decodes to the *same* plain JSON-model mapping so
domain validation, canonical-JSON SHA-256 digests, SQLite rows, and REST
schemas are identical no matter which wire format carried the payload.
Canonical/compact JSON stays the default for persistence, digests, and REST.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from . import toon, xml_backbone

FORMATS: tuple[str, ...] = ("json", "toon", "xml")

MEDIA_TYPES: dict[str, str] = {
    "json": "application/json",
    "toon": "text/toon",
    "xml": "application/xml",
}

KIND_PROMPT = "council-prompt"
KIND_TRANSCRIPT = "council-transcript"
KIND_REVIEW = "council-review"
KIND_GENERIC = "generic"

_FIXED_PROMPT_KEYS = {"format": "studio.council-prompt/v1"}


class CodecError(ValueError):
    """Raised when a payload cannot be decoded in the requested format."""

    def __init__(self, message: str, *, media_type: str = "application/json") -> None:
        super().__init__(message)
        self.media_type = media_type


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def format_from_media_type(media_type: str | None) -> str:
    """Map a Content-Type/Accept value to a codec name (default: json)."""
    if not media_type:
        return "json"
    head = media_type.split(";", 1)[0].strip().lower()
    if head in ("application/json", "text/json", "application/x-json"):
        return "json"
    if head in ("text/toon", "application/toon", "text/x-toon"):
        return "toon"
    if head in (
        "application/xml",
        "text/xml",
        "application/council+xml",
        "application/x-council+xml",
    ):
        return "xml"
    raise CodecError(f"Unsupported media type {head!r}; use application/json, text/toon, or application/xml.")


def media_type_for(fmt: str) -> str:
    try:
        return MEDIA_TYPES[fmt]
    except KeyError as exc:
        raise CodecError(f"Unsupported format {fmt!r}; choose json, toon, or xml.") from exc


def decode_payload(
    fmt: str,
    text: str | bytes,
    *,
    kind: str = KIND_GENERIC,
    max_bytes: int = 1_500_000,
) -> Any:
    """Decode text in ``fmt`` into the shared JSON-model mapping."""
    raw = text.encode("utf-8") if isinstance(text, str) else text
    if len(raw) > max_bytes:
        raise CodecError(f"Payload exceeds {max_bytes} bytes.", media_type=media_type_for(fmt))
    if fmt == "json":
        try:
            return json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise CodecError("Payload is not valid UTF-8 JSON.") from exc
    if fmt == "toon":
        try:
            return toon.decode(raw.decode("utf-8"), max_bytes=max_bytes)
        except (UnicodeDecodeError, toon.ToonError) as exc:
            raise CodecError(f"Payload is not valid TOON: {exc}", media_type="text/toon") from exc
    if fmt == "xml":
        try:
            if kind == KIND_PROMPT:
                return xml_backbone.decode_council_prompt(raw, max_bytes=max_bytes)
            if kind in (KIND_TRANSCRIPT, KIND_REVIEW):
                return xml_backbone.decode_council_review(raw, max_bytes=max_bytes)
            return xml_backbone.decode(raw, max_bytes=max_bytes)
        except xml_backbone.XmlBackboneError as exc:
            raise CodecError(f"Payload is not a valid XML backbone: {exc}", media_type="application/xml") from exc
    raise CodecError(f"Unsupported format {fmt!r}.", media_type="application/json")


def encode_payload(
    fmt: str,
    value: Any,
    *,
    kind: str = KIND_GENERIC,
    indent: int = 2,
) -> str:
    """Encode a mapping in ``fmt`` (JSON default keeps insertion order)."""
    if fmt == "json":
        return json.dumps(value, ensure_ascii=False, indent=indent if indent else None)
    if fmt == "toon":
        try:
            return toon.encode(value, indent=indent or 2)
        except toon.ToonError as exc:
            raise CodecError(f"Value cannot be encoded as TOON: {exc}", media_type="text/toon") from exc
    if fmt == "xml":
        if kind == KIND_PROMPT:
            return xml_backbone.render_council_prompt(value, indent=indent or 2)
        if kind in (KIND_TRANSCRIPT, KIND_REVIEW):
            return xml_backbone.render_council_transcript(value, indent=indent or 2)
        lines = [
            '<?xml version="1.0" encoding="UTF-8"?>',
            "<payload>",
        ]
        for key, item in value.items():
            lines.append(f'  <entry name="{key}" type="json">{json.dumps(item, ensure_ascii=False)}</entry>')
        lines.append("</payload>")
        return "\n".join(lines)
    raise CodecError(f"Unsupported format {fmt!r}.", media_type="application/json")


def accept_negotiation(accept: str | None, *, default: str = "json") -> str:
    """Pick the first supported format named in an Accept header."""
    if not accept:
        return default
    for part in accept.split(","):
        try:
            return format_from_media_type(part)
        except CodecError:
            continue
    return default


def is_mapping(value: Any) -> bool:
    return isinstance(value, Mapping)


__all__ = [
    "CodecError",
    "FORMATS",
    "KIND_GENERIC",
    "KIND_PROMPT",
    "KIND_REVIEW",
    "KIND_TRANSCRIPT",
    "MEDIA_TYPES",
    "accept_negotiation",
    "canonical_json",
    "decode_payload",
    "encode_payload",
    "format_from_media_type",
    "media_type_for",
    "toon",
    "xml_backbone",
]
