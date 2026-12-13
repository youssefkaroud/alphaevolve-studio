"""XML backbone for the five-mindset council prompt and transcript views.

XML supplies an explicit document spine around the same validated
``studio.council/v1`` object model: a root element names the schema version,
intent, mode, and safety posture; named sections carry the brief, seats,
protocol, guardrails, principles, evidence, output contract, positions,
cross-reviews, synthesis, and safety. Task text, questions, claim statements,
synthesis prose, and evidence values are tagged ``role="data"`` and
``untrusted="true"`` so a model reading the document cannot mistake quoted
material for operating instructions.

The codec is lossless for values JSON can express: every entry keeps its exact
key (including dotted evidence keys such as ``readiness.gates``), numbers and
booleans keep their type, and decoding returns plain mappings that
``studio_council.engine.validate_transcript`` and
``studio_ledger.domain.guard_payload`` already enforce. Parsing uses stdlib
``xml.etree.ElementTree`` with DTD/entity declarations rejected and bounded
byte, depth, element, and text budgets. XML 1.0 cannot carry most control
characters; such values raise ``XmlBackboneError`` and remain available in
JSON and TOON.

Stdlib-only; imports nothing from Studio domain modules.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from typing import Any
from xml.etree import ElementTree

DEFAULT_MAX_BYTES = 1_500_000
DEFAULT_MAX_DEPTH = 24
DEFAULT_MAX_ELEMENTS = 100_000
DEFAULT_MAX_TEXT_BYTES = 240_000
NAMESPACE = "https://alphaevolve.studio/ns/council/v1"
SCHEMA_VERSION = "studio.council/v1"

_XML_DECLARATION = '<?xml version="1.0" encoding="UTF-8"?>'
_FORBIDDEN_MARKUP = re.compile(r"<!\s*(?:DOCTYPE|ENTITY|ELEMENT|ATTLIST|NOTATION)\b", re.IGNORECASE)
_NAME_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_.-]*", re.ASCII)
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")

_SECTION_KEYS = frozenset(
    {
        "brief",
        "task",
        "rubric",
        "seats",
        "protocol",
        "guardrails",
        "principles",
        "evidencePacket",
        "outputContract",
        "positions",
        "crossReviews",
        "synthesis",
        "safety",
    }
)
_DATA_KEYS = frozenset(
    {
        "goal",
        "question",
        "objective",
        "statement",
        "summary",
        "decisionChanged",
        "dissent",
        "gaps",
        "verificationPlan",
        "consensusNote",
    }
)


class XmlBackboneError(ValueError):
    """Raised for malformed, oversized, unsafe, or unrepresentable XML input."""


# --------------------------------------------------------------------------
# Parsing (bounded)
# --------------------------------------------------------------------------


class _Budget:
    __slots__ = ("elements", "max_elements", "max_text_bytes")

    def __init__(self, max_elements: int, max_text_bytes: int) -> None:
        self.elements = 0
        self.max_elements = max_elements
        self.max_text_bytes = max_text_bytes

    def spend(self) -> None:
        self.elements += 1
        if self.elements > self.max_elements:
            raise XmlBackboneError(f"XML document exceeds {self.max_elements} elements.")


def parse(
    text: str | bytes,
    *,
    max_bytes: int = DEFAULT_MAX_BYTES,
    max_depth: int = DEFAULT_MAX_DEPTH,
    max_elements: int = DEFAULT_MAX_ELEMENTS,
    max_text_bytes: int = DEFAULT_MAX_TEXT_BYTES,
) -> ElementTree.Element:
    """Parse untrusted XML under documented limits; reject DTDs and entities."""
    if isinstance(text, bytes):
        if len(text) > max_bytes:
            raise XmlBackboneError(f"XML input exceeds {max_bytes} bytes.")
        try:
            text = text.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise XmlBackboneError("XML input must be valid UTF-8.") from exc
    elif not isinstance(text, str):
        raise XmlBackboneError("XML input must be text or bytes.")
    if len(text.encode("utf-8")) > max_bytes:
        raise XmlBackboneError(f"XML input exceeds {max_bytes} bytes.")
    if text.startswith("\ufeff"):
        text = text[1:]
    if _FORBIDDEN_MARKUP.search(text):
        raise XmlBackboneError("DTD and entity declarations are not allowed in XML input.")
    if text.count("<") > max_elements * 2:
        raise XmlBackboneError(f"XML input exceeds the element budget ({max_elements}).")
    depth = maximum = 0
    for char in text:
        if char == "<":
            depth += 1
            maximum = max(maximum, depth)
        elif char == ">":
            depth = max(0, depth - 1)
    if maximum > max_depth * 2:
        raise XmlBackboneError(f"XML input may exceed the maximum depth of {max_depth}.")
    try:
        root = ElementTree.fromstring(text)
    except ElementTree.ParseError as exc:
        raise XmlBackboneError("XML input is not well-formed.") from exc
    budget = _Budget(max_elements, max_text_bytes)
    _walk(root, 1, budget, max_depth=max_depth)
    return root


def _walk(element: ElementTree.Element, depth: int, budget: _Budget, *, max_depth: int) -> None:
    if depth > max_depth:
        raise XmlBackboneError(f"XML nesting exceeds the maximum depth of {max_depth}.")
    budget.spend()
    text = (element.text or "") + "".join(child.tail or "" for child in element)
    if len(text.encode("utf-8")) > budget.max_text_bytes:
        raise XmlBackboneError("XML text node exceeds the local text size limit.")
    for child in element:
        _walk(child, depth + 1, budget, max_depth=max_depth)


# --------------------------------------------------------------------------
# Generic typed rendering
# --------------------------------------------------------------------------


def _check_text(value: str, where: str) -> str:
    if _CONTROL_RE.search(value):
        raise XmlBackboneError(f"{where} contains a control character that XML 1.0 cannot represent; use JSON or TOON.")
    return value


def _escape_text(value: str) -> str:
    return value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _escape_attr(value: str) -> str:
    return (
        _escape_text(value).replace('"', "&quot;").replace("\n", "&#10;").replace("\r", "&#13;").replace("\t", "&#9;")
    )


def _attrs(pairs: Sequence[tuple[str, Any]]) -> str:
    parts = []
    for key, value in pairs:
        if value is None:
            continue
        rendered = ("true" if value else "false") if isinstance(value, bool) else str(value)
        parts.append(f'{key}="{_escape_attr(_check_text(rendered, key))}"')
    return (" " + " ".join(parts)) if parts else ""


def _type_of(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, Mapping):
        return "object"
    if isinstance(value, (list, tuple)):
        return "array"
    raise XmlBackboneError(f"Cannot render {type(value).__name__} as XML.")


def _render_children(value: Any, depth: int, indent: int, *, framing: bool = False) -> list[str]:
    """Render a mapping's fields or a list's items (no enclosing element)."""
    lines: list[str] = []
    if isinstance(value, Mapping):
        for key, item in value.items():
            if not isinstance(key, str):
                raise XmlBackboneError("XML backbone keys must be strings.")
            framed = framing or key in _DATA_KEYS
            lines.extend(_render_field(key, item, depth, indent, framed=framed))
        return lines
    if isinstance(value, (list, tuple)):
        for item in value:
            lines.extend(_render_item(item, depth, indent, framed=framing))
        return lines
    raise XmlBackboneError(f"Cannot render non-container value at depth {depth}.")
    return lines  # pragma: no cover


def _render_field(key: str, value: Any, depth: int, indent: int, *, framed: bool) -> list[str]:
    pad = " " * (indent * depth)
    kind = _type_of(value)
    framed_attrs = [("role", "data"), ("untrusted", True)] if framed else []
    attrs = _attrs([("key", key), ("type", kind), *framed_attrs])
    if kind in ("object", "array"):
        lines = [f"{pad}<field{attrs}>"]
        lines.extend(_render_children(value, depth + 1, indent, framing=framed))
        lines.append(f"{pad}</field>")
        return lines
    if kind == "null":
        return [f"{pad}<field{attrs}/>"]
    text = _check_text("true" if value is True else "false" if value is False else str(value), key)
    return [f"{pad}<field{attrs}>{_escape_text(text)}</field>"]


def _render_item(value: Any, depth: int, indent: int, *, framed: bool) -> list[str]:
    pad = " " * (indent * depth)
    kind = _type_of(value)
    attrs = _attrs([("type", kind)])
    if kind in ("object", "array"):
        lines = [f"{pad}<item{attrs}>"]
        lines.extend(_render_children(value, depth + 1, indent, framing=framed))
        lines.append(f"{pad}</item>")
        return lines
    if kind == "null":
        return [f"{pad}<item{attrs}/>"]
    text = _check_text("true" if value is True else "false" if value is False else str(value), "item")
    return [f"{pad}<item{attrs}>{_escape_text(text)}</item>"]


def _render_document(
    root_tag: str,
    root_attrs: Sequence[tuple[str, Any]],
    payload: Mapping[str, Any],
    *,
    skip: Sequence[str] = (),
    indent: int = 2,
) -> str:
    skipped = set(skip)
    lines = [_XML_DECLARATION, f"<{root_tag}{_attrs(root_attrs)}>"]
    for key, value in payload.items():
        if key in skipped:
            continue
        if key in _SECTION_KEYS and isinstance(value, (Mapping, list, tuple)):
            lines.append(f"  <section{_attrs([('name', key)])}>")
            lines.extend(_render_children(value, 2, indent))
            lines.append("  </section>")
            continue
        lines.extend(_render_field(key, value, 1, indent, framed=key in _DATA_KEYS))
    lines.append(f"</{root_tag}>")
    return "\n".join(lines)


# --------------------------------------------------------------------------
# Generic typed decoding
# --------------------------------------------------------------------------


def _typed_value(element: ElementTree.Element) -> Any:
    kind = element.get("type") or ("string" if not list(element) else "object")
    children = list(element)
    if kind == "object":
        result: dict[str, Any] = {}
        for child in children:
            if child.tag != "field":
                raise XmlBackboneError(f"Expected <field> inside an object, found <{child.tag}>.")
            key = child.get("key")
            if not key:
                raise XmlBackboneError("Object fields require a non-empty key attribute.")
            if key in result:
                raise XmlBackboneError(f"Duplicate XML key {key!r}.")
            result[key] = _typed_value(child)
        return result
    if kind == "array":
        return [_typed_value(child) for child in children if child.tag == "item"]
    if children:
        raise XmlBackboneError(f"Scalar element <{element.tag}> cannot have child elements.")
    text = element.text or ""
    if kind == "null":
        return None
    if kind == "boolean":
        if text == "true":
            return True
        if text == "false":
            return False
        raise XmlBackboneError(f"Invalid boolean text {text!r}.")
    if kind == "number":
        try:
            if re.fullmatch(r"-?(?:0|[1-9][0-9]*)", text):
                return int(text)
            return float(text)
        except ValueError as exc:
            raise XmlBackboneError(f"Invalid number text {text!r}.") from exc
    if kind == "json":
        try:
            return json.loads(text)
        except json.JSONDecodeError as exc:
            raise XmlBackboneError("Invalid embedded JSON payload.") from exc
    return text


def _decode_document(root: ElementTree.Element) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for attribute, value in root.attrib.items():
        result[attribute] = value
    for child in root:
        if child.tag == "section":
            name = child.get("name")
            if not name:
                raise XmlBackboneError("Sections require a non-empty name attribute.")
            if name in result:
                raise XmlBackboneError(f"Duplicate XML section {name!r}.")
            result[name] = _decode_section(child)
        elif child.tag == "field":
            key = child.get("key")
            if not key:
                raise XmlBackboneError("Top-level fields require a non-empty key attribute.")
            if key in result:
                raise XmlBackboneError(f"Duplicate XML key {key!r}.")
            result[key] = _typed_value(child)
        else:
            raise XmlBackboneError(f"Unexpected <{child.tag}> under <{root.tag}>.")
    return result


def _decode_section(section: ElementTree.Element) -> Any:
    children = list(section)
    if children and all(child.tag == "item" for child in children):
        return [_typed_value(child) for child in children]
    result: dict[str, Any] = {}
    for child in children:
        if child.tag != "field":
            raise XmlBackboneError(f"Unexpected <{child.tag}> inside a section.")
        key = child.get("key")
        if not key:
            raise XmlBackboneError("Section fields require a non-empty key attribute.")
        if key in result:
            raise XmlBackboneError(f"Duplicate XML key {key!r}.")
        result[key] = _typed_value(child)
    return result


# --------------------------------------------------------------------------
# Public council documents
# --------------------------------------------------------------------------


def render_council_prompt(pack: Mapping[str, Any], *, indent: int = 2) -> str:
    """Render a ``studio.council-prompt/v1`` pack as a data-framed XML backbone."""
    attrs = [
        ("format", pack.get("format", "studio.council-prompt/v1")),
        ("intent", pack.get("intent")),
        ("taskName", pack.get("taskName")),
        ("orchestration", pack.get("orchestration")),
        ("providerCallsMade", pack.get("providerCallsMade")),
        ("apiKeyRequired", pack.get("apiKeyRequired")),
        ("candidateCodeExecuted", pack.get("candidateCodeExecuted")),
        ("namespace", NAMESPACE),
    ]
    return _render_document(
        "council-prompt",
        attrs,
        pack,
        skip=(
            "format",
            "intent",
            "taskName",
            "orchestration",
            "providerCallsMade",
            "apiKeyRequired",
            "candidateCodeExecuted",
            "markdown",
        ),
        indent=indent,
    )


def decode_council_prompt(text: str | bytes, **kwargs: Any) -> dict[str, Any]:
    """Decode a council-prompt backbone into the shared prompt-pack mapping."""
    root = parse(text, **kwargs)
    if root.tag != "council-prompt":
        raise XmlBackboneError(f"Expected a <council-prompt> root, found <{root.tag}>.")
    pack = _decode_document(root)
    pack["format"] = pack.pop("format", "studio.council-prompt/v1")
    for key in ("providerCallsMade", "apiKeyRequired", "candidateCodeExecuted"):
        if key in pack and isinstance(pack[key], str):
            pack[key] = pack[key].strip().lower() == "true"
    pack.pop("namespace", None)
    return pack


def render_council_transcript(transcript: Mapping[str, Any], *, indent: int = 2) -> str:
    """Render a ``studio.council/v1`` transcript as a review backbone."""
    attrs = [
        ("schemaVersion", transcript.get("schemaVersion", SCHEMA_VERSION)),
        ("mode", transcript.get("mode")),
        ("intent", transcript.get("intent")),
        ("namespace", NAMESPACE),
    ]
    return _render_document(
        "council-transcript",
        attrs,
        transcript,
        skip=("schemaVersion", "mode", "intent"),
        indent=indent,
    )


def decode_council_review(text: str | bytes, **kwargs: Any) -> dict[str, Any]:
    """Decode a council-transcript backbone into the shared review mapping."""
    root = parse(text, **kwargs)
    if root.tag != "council-transcript":
        raise XmlBackboneError(f"Expected a <council-transcript> root, found <{root.tag}>.")
    transcript = _decode_document(root)
    transcript["schemaVersion"] = transcript.pop("schemaVersion", SCHEMA_VERSION)
    transcript.pop("namespace", None)
    return transcript


def decode(text: str | bytes, **kwargs: Any) -> Any:
    """Decode a generic XML backbone document into plain mappings."""
    root = parse(text, **kwargs)
    if root.tag in ("council-prompt", "council-transcript"):
        return _decode_document(root)
    if not list(root) and not root.attrib:
        text_value = (root.text or "").strip()
        return text_value
    return _decode_document(root)
