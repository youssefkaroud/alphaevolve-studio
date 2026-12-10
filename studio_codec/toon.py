"""Bounded stdlib codec for TOON (Token-Oriented Object Notation) v4.4.

TOON is a lossless, LLM-friendly rendering of the JSON data model that shines
for uniform object arrays and tabular evidence. JSON stays the programmatic
default in Studio: canonical JSON is used for digests, SQLite rows, and REST
bodies, while TOON is an alternate prompt/export view decoded back into the
same validated mappings before any domain rule runs.

Implemented from the public specification (toon-format/spec, MIT, © 2025-2026
Johann Schopplich); no upstream TypeScript is vendored. The encoder emits the
canonical forms of §7-§11. The decoder is strict where the spec says strict
(indentation, escapes, header counts and widths, duplicate keys) and
defensive beyond it: a declared ``[N]`` is never used for preallocation, and
byte, line, depth, and node limits bound every decode.

Stdlib-only; imports nothing from Studio domain modules.
"""

from __future__ import annotations

import bisect
import json
import math
import re
from collections.abc import Mapping, Sequence
from typing import Any

DEFAULT_MAX_BYTES = 1_500_000
DEFAULT_MAX_LINES = 100_000
DEFAULT_MAX_DEPTH = 24
MAX_SUPPORTED_DEPTH = 64
DEFAULT_MAX_NODES = 200_000
DEFAULT_INDENT = 2

_ESCAPE_MAP = {"\\": "\\", '"': '"', "n": "\n", "r": "\r", "t": "\t"}
_KEY_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_.]*", re.ASCII)
_NUMBER_RE = re.compile(r"-?(?:0|[1-9][0-9]*|(?:0|[1-9][0-9]*)\.[0-9]+)(?:[eE][+-]?[0-9]+)?", re.ASCII)
_NUMERIC_LIKE_RE = re.compile(
    r"[+-]?[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?", re.ASCII | re.IGNORECASE
)
_QUOTE_REQUIRED_RE = re.compile(r'[:\\"\[\]{}]')
_RESERVED = frozenset({"true", "false", "null"})


class ToonError(ValueError):
    """Raised for malformed TOON input or values outside the JSON data model."""


# --------------------------------------------------------------------------
# Encoder
# --------------------------------------------------------------------------


def _is_primitive(value: Any) -> bool:
    return value is None or isinstance(value, (str, bool, int, float))


def _format_number(number: float) -> str:
    # §2 canonicalizes 0.0/-0.0 to "0", but Studio's canonical-JSON digests
    # distinguish float 0.0 from int 0. Emit "0.0"/"-0.0" so a TOON round-trip
    # stays byte-identical to the JSON object model (documented deviation).
    if number == 0:
        return "-0.0" if math.copysign(1.0, number) < 0 else "0.0"
    if number.is_integer() and abs(number) < 1e21:
        return f"{int(number)}.0"
    magnitude = abs(number)
    if 1e-6 <= magnitude < 1e21:
        text = repr(number)
        if "e" in text or "E" in text:
            text = f"{number:.17f}".rstrip("0")
            if text.endswith("."):
                text = text[:-1]
        if "." in text:
            text = text.rstrip("0").rstrip(".")
        return "0" if text in ("-0", "") else text
    text = f"{number:.15e}"
    if float(text) != number:
        text = f"{number:.17e}"
    mantissa, exponent = text.split("e")
    mantissa = mantissa.rstrip("0").rstrip(".")
    sign = "-" if exponent.startswith("-") else "+"
    digits = exponent.lstrip("+-").lstrip("0") or "0"
    return f"{mantissa}e{sign}{digits}"


def _quote(text: str) -> str:
    parts = ['"']
    for char in text:
        codepoint = ord(char)
        if char == "\\":
            parts.append("\\\\")
        elif char == '"':
            parts.append('\\"')
        elif char == "\n":
            parts.append("\\n")
        elif char == "\r":
            parts.append("\\r")
        elif char == "\t":
            parts.append("\\t")
        elif codepoint < 0x20:
            parts.append(f"\\u{codepoint:04x}")
        else:
            parts.append(char)
    parts.append('"')
    return "".join(parts)


def _needs_quotes(text: str, delimiter: str) -> bool:
    if text == "":
        return True
    if text[0] in (" ", "\t") or text[-1] in (" ", "\t"):
        return True
    if text in _RESERVED or _NUMERIC_LIKE_RE.fullmatch(text):
        return True
    if _QUOTE_REQUIRED_RE.search(text) or delimiter in text:
        return True
    if any(ord(char) < 0x20 for char in text):
        return True
    return text[0] in ("-", "#")


def _encode_key(key: str, delimiter: str = ",") -> str:
    if _KEY_RE.fullmatch(key):
        return key
    return _quote(key)


def _encode_primitive(value: Any, delimiter: str, *, at_root: bool = False) -> str:
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return "null" if not math.isfinite(value) else _format_number(value)
    if isinstance(value, str):
        if at_root and value.startswith("\ufeff"):
            return _quote(value)
        return _quote(value) if _needs_quotes(value, delimiter) else value
    raise ToonError(f"Expected a primitive value, found {type(value).__name__}.")


_Shape = list[tuple[str, "_Shape | None"]]


def _uniform_shape(node: Any) -> _Shape | None:
    if not isinstance(node, Mapping) or not node:
        return None
    shape: _Shape = []
    for key, value in node.items():
        if isinstance(value, Mapping):
            child = _uniform_shape(value)
            if child is None:
                return None
            shape.append((key, child))
        elif _is_primitive(value):
            shape.append((key, None))
        else:
            return None
    return shape


def _tabular_shape(items: Sequence[Any]) -> _Shape | None:
    if not items:
        return None
    first = _uniform_shape(items[0])
    if first is None:
        return None
    for item in items[1:]:
        if _uniform_shape(item) != first:
            return None
    return first


def _leaves(shape: _Shape) -> list[str]:
    names: list[str] = []
    for name, children in shape:
        if children is None:
            names.append(name)
        else:
            names.extend(_leaves(children))
    return names


def _fields_header(shape: _Shape) -> str:
    parts: list[str] = []
    for name, children in shape:
        if children is None:
            parts.append(_encode_key(name))
        else:
            parts.append(f"{_encode_key(name)}{_fields_header(children)}")
    return "{" + ",".join(parts) + "}"


def _row_cells(node: Mapping[str, Any], shape: _Shape, delimiter: str) -> list[str]:
    cells: list[str] = []
    for name, children in shape:
        value = node[name]
        if children is None:
            cells.append(_encode_primitive(value, delimiter))
        else:
            cells.extend(_row_cells(value, children, delimiter))
    return cells


def _keyed_tabular_shape(value: Mapping[str, Any]) -> _Shape | None:
    if len(value) < 2:
        return None
    entries = list(value.values())
    if not all(isinstance(entry, Mapping) and entry for entry in entries):
        return None
    return _tabular_shape(entries)


def _validate_model(value: Any, depth: int = 0, limit: int = MAX_SUPPORTED_DEPTH) -> None:
    if depth > limit:
        raise ToonError(f"Value exceeds maximum depth of {limit}.")
    if _is_primitive(value):
        if isinstance(value, str) and any(0xD800 <= ord(char) <= 0xDFFF for char in value):
            raise ToonError("TOON cannot encode lone surrogate code points.")
        return
    if isinstance(value, Mapping):
        for key, item in value.items():
            if not isinstance(key, str):
                raise ToonError("TOON object keys must be strings.")
            if any(0xD800 <= ord(char) <= 0xDFFF for char in key):
                raise ToonError("TOON keys cannot contain lone surrogate code points.")
            _validate_model(item, depth + 1, limit)
        return
    if isinstance(value, (list, tuple)):
        for item in value:
            _validate_model(item, depth + 1, limit)
        return
    raise ToonError(f"Unsupported value type for TOON: {type(value).__name__}")


class _Encoder:
    def __init__(self, indent: int) -> None:
        if not isinstance(indent, int) or isinstance(indent, bool) or not 1 <= indent <= 8:
            raise ToonError("indent must be an integer between 1 and 8.")
        self.indent = indent
        self.lines: list[str] = []

    def emit(self, depth: int, text: str) -> None:
        self.lines.append(" " * (self.indent * depth) + text)

    def encode(self, value: Any) -> str:
        _validate_model(value)
        if isinstance(value, Mapping):
            if value:
                self.object_fields(value, 0)
        elif isinstance(value, (list, tuple)):
            if value:
                self.array(list(value), 0, key=None)
            else:
                self.lines.append("[]")
        else:
            if value is None or not isinstance(value, (list, tuple)):
                self.emit(0, _encode_primitive(value, ",", at_root=True))
        return "\n".join(self.lines)

    def object_fields(self, node: Mapping[str, Any], depth: int) -> None:
        shape = _keyed_tabular_shape(node)
        if shape is not None and depth == 0:
            self.keyed_rows(node, 0, key=None, shape=shape)
            return
        for key, value in node.items():
            self.field(depth, key, value)

    def field(self, depth: int, key: str, value: Any) -> None:
        name = _encode_key(key)
        if isinstance(value, Mapping):
            if not value:
                self.emit(depth, f"{name}:")
                return
            shape = _keyed_tabular_shape(value)
            if shape is not None:
                self.keyed_rows(value, depth, key=key, shape=shape)
                return
            self.emit(depth, f"{name}:")
            self.object_fields(value, depth + 1)
            return
        if isinstance(value, (list, tuple)):
            if not value:
                self.emit(depth, f"{name}: []")
                return
            self.array(list(value), depth, key=key)
            return
        self.emit(depth, f"{name}: {_encode_primitive(value, ',')}")

    def keyed_rows(self, node: Mapping[str, Any], depth: int, *, key: str | None, shape: _Shape) -> None:
        prefix = _encode_key(key) if key is not None else ""
        self.emit(depth, f"{prefix}[{len(node)}:]{_fields_header(shape)}:")
        for entry_key, entry in node.items():
            cells = _row_cells(entry, shape, ",")
            self.emit(depth + 1, f"{_encode_key(entry_key)}: {','.join(cells)}")

    def array(self, items: list[Any], depth: int, *, key: str | None) -> None:
        prefix = _encode_key(key) if key is not None else ""
        if all(_is_primitive(item) for item in items):
            cells = ",".join(_encode_primitive(item, ",") for item in items)
            self.emit(depth, f"{prefix}[{len(items)}]: {cells}")
            return
        shape = _tabular_shape(items)
        if shape is not None:
            self.emit(depth, f"{prefix}[{len(items)}]{_fields_header(shape)}:")
            for item in items:
                self.emit(depth + 1, ",".join(_row_cells(item, shape, ",")))
            return
        self.emit(depth, f"{prefix}[{len(items)}]:")
        for item in items:
            self.list_item(item, depth + 1)

    def list_item(self, item: Any, depth: int) -> None:
        if isinstance(item, Mapping):
            self.object_item(item, depth)
            return
        if isinstance(item, (list, tuple)):
            values = list(item)
            if not values:
                self.emit(depth, "- [0]:")
            elif all(_is_primitive(value) for value in values):
                cells = ",".join(_encode_primitive(value, ",") for value in values)
                self.emit(depth, f"- [{len(values)}]: {cells}")
            else:
                self.emit(depth, f"- [{len(values)}]:")
                for value in values:
                    self.list_item(value, depth + 2)
            return
        self.emit(depth, f"- {_encode_primitive(item, ',')}")

    def object_item(self, item: Mapping[str, Any], depth: int) -> None:
        if not item:
            self.emit(depth, "-")
            return
        keys = list(item.keys())
        first_key = keys[0]
        first_value = item[first_key]
        name = _encode_key(first_key)
        if isinstance(first_value, Mapping):
            if not first_value:
                self.emit(depth, f"- {name}:")
            else:
                shape = (
                    _tabular_shape(list(first_value.values()))
                    if _keyed_tabular_shape(first_value)
                    else None
                )
                if shape is not None:
                    self.first_keyed_rows(first_value, depth, key=first_key, shape=shape)
                else:
                    self.emit(depth, f"- {name}:")
                    self.object_fields(first_value, depth + 2)
        elif isinstance(first_value, (list, tuple)):
            values = list(first_value)
            if not values:
                self.emit(depth, f"- {name}: []")
            else:
                self.first_array(values, depth, key=first_key)
        elif _is_primitive(first_value):
            self.emit(depth, f"- {name}: {_encode_primitive(first_value, ',')}")
        else:
            raise ToonError(f"Unsupported list-item value for key {first_key!r}.")
        for key in keys[1:]:
            self.field(depth + 1, key, item[key])

    def first_keyed_rows(self, node: Mapping[str, Any], depth: int, *, key: str, shape: _Shape) -> None:
        """Keyed tabular object as a list item's first field (§10: scope at d+2)."""
        self.emit(depth, f"- {_encode_key(key)}[{len(node)}:]{_fields_header(shape)}:")
        for entry_key, entry in node.items():
            cells = _row_cells(entry, shape, ",")
            self.emit(depth + 2, f"{_encode_key(entry_key)}: {','.join(cells)}")

    def first_array(self, items: list[Any], depth: int, *, key: str) -> None:
        """Array as a list item's first field; non-inline forms nest one level deeper."""
        name = _encode_key(key)
        if all(_is_primitive(item) for item in items):
            cells = ",".join(_encode_primitive(item, ",") for item in items)
            self.emit(depth, f"- {name}[{len(items)}]: {cells}")
            return
        shape = _tabular_shape(items)
        if shape is not None:
            self.emit(depth, f"- {name}[{len(items)}]{_fields_header(shape)}:")
            for item in items:
                self.emit(depth + 2, ",".join(_row_cells(item, shape, ",")))
            return
        self.emit(depth, f"- {name}[{len(items)}]:")
        for item in items:
            self.list_item(item, depth + 2)


def encode(value: Any, *, indent: int = DEFAULT_INDENT) -> str:
    """Encode a JSON-model value as canonical TOON text (no trailing newline)."""
    return _Encoder(indent).encode(value)


dumps = encode


# --------------------------------------------------------------------------
# Decoder
# --------------------------------------------------------------------------


class _Line:
    __slots__ = ("number", "depth", "content")

    def __init__(self, number: int, depth: int, content: str) -> None:
        self.number = number
        self.depth = depth
        self.content = content


class _FieldNode:
    __slots__ = ("name", "children")

    def __init__(self, name: str) -> None:
        self.name = name
        self.children: list[_FieldNode] = []


class _ArrayHeader:
    __slots__ = ("key", "length", "delimiter", "fields", "leaves", "keyed", "inline", "remainder")

    def __init__(self) -> None:
        self.key: str | None = None
        self.length = 0
        self.delimiter = ","
        self.fields: list[_FieldNode] | None = None
        self.leaves: list[str] = []
        self.keyed = False
        self.inline: str | None = None
        self.remainder = ""


def _scan_quoted(text: str, start: int) -> int:
    index = start + 1
    while index < len(text):
        char = text[index]
        if char == "\\":
            index += 2
            continue
        if char == '"':
            return index + 1
        index += 1
    return -1


def _find_unquoted(text: str, target: str) -> int:
    index = 0
    while index < len(text):
        char = text[index]
        if char == '"':
            end = _scan_quoted(text, index)
            if end < 0:
                return -1
            index = end
            continue
        if char == target:
            return index
        index += 1
    return -1


def _unescape(text: str) -> str:
    if not text.startswith('"'):
        raise ToonError("Quoted strings must start with a double quote.")
    chars: list[str] = []
    index = 1
    while index < len(text):
        char = text[index]
        if char == '"':
            if index != len(text) - 1:
                raise ToonError("Unexpected characters after a closing quote.")
            return "".join(chars)
        if char == "\\":
            index += 1
            if index >= len(text):
                raise ToonError("Unterminated escape sequence.")
            escape = text[index]
            if escape in _ESCAPE_MAP:
                chars.append(_ESCAPE_MAP[escape])
            elif escape == "u":
                hex_digits = text[index + 1 : index + 5]
                if len(hex_digits) != 4 or not re.fullmatch(r"[0-9A-Fa-f]{4}", hex_digits):
                    raise ToonError("Invalid \\u escape sequence.")
                codepoint = int(hex_digits, 16)
                if 0xD800 <= codepoint <= 0xDFFF:
                    raise ToonError("Surrogate code points are not allowed in TOON escapes.")
                chars.append(chr(codepoint))
                index += 4
            else:
                raise ToonError(f"Invalid escape sequence '\\{escape}'.")
        else:
            chars.append(char)
        index += 1
    raise ToonError("Unterminated quoted string.")


def _decode_key_text(raw: str) -> str:
    """Literal key token (§7.4): any non-empty text before the first unquoted colon."""
    text = raw.strip(" ")
    if not text:
        raise ToonError("Object keys cannot be empty.")
    if text.startswith('"'):
        return _unescape(text)
    return text


def _parse_key_value(content: str) -> tuple[str, str] | None:
    if content.startswith('"'):
        end = _scan_quoted(content, 0)
        if end < 0 or not content[end:].startswith(":"):
            return None
        return _unescape(content[:end]), content[end + 1 :].strip(" ")
    colon = _find_unquoted(content, ":")
    if colon < 0:
        return None
    return _decode_key_text(content[:colon]), content[colon + 1 :].strip(" ")


def _parse_fields(text: str, delimiter: str) -> list[_FieldNode]:
    roots: list[_FieldNode] = []
    stack: list[list[_FieldNode]] = [roots]
    buffer: list[str] = []
    quoted = False
    escaped = False
    expect_name = True
    node_stack: list[_FieldNode] = []

    def finish(allow_empty: bool = False) -> None:
        nonlocal expect_name
        raw = "".join(buffer).strip(" ")
        buffer.clear()
        if not raw:
            if allow_empty and not expect_name:
                return
            raise ToonError("Field names cannot be empty.")
        name = _decode_key_text(raw)
        siblings = stack[-1]
        if any(existing.name == name for existing in siblings):
            raise ToonError(f"Duplicate field name {name!r}.")
        siblings.append(_FieldNode(name))
        node_stack.append(siblings[-1])
        expect_name = False

    index = 0
    while index < len(text):
        char = text[index]
        if quoted:
            buffer.append(char)
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                quoted = False
            index += 1
            continue
        if char == '"':
            quoted = True
            buffer.append(char)
            index += 1
            continue
        if char == "{":
            finish()
            opening = node_stack.pop()
            stack.append(opening.children)
            expect_name = True
            index += 1
            continue
        if char == "}":
            if not buffer and not expect_name:
                pass
            elif buffer:
                finish()
            else:
                raise ToonError("Field groups cannot end without a field name.")
            if len(stack) == 1:
                raise ToonError("Unbalanced '}' in field list.")
            stack.pop()
            expect_name = False
            index += 1
            continue
        if char == delimiter:
            if buffer:
                finish()
            elif expect_name:
                raise ToonError("Field names cannot be empty.")
            expect_name = True
            index += 1
            continue
        buffer.append(char)
        index += 1
    if quoted:
        raise ToonError("Unterminated quoted field name.")
    if buffer:
        finish()
    elif expect_name and len(stack) > 1:
        raise ToonError("Field groups cannot end without a field name.")
    if len(stack) != 1:
        raise ToonError("Unbalanced '{' in field list.")
    if not roots:
        raise ToonError("Field lists cannot be empty.")
    return roots


def _field_leaves(fields: Sequence[_FieldNode]) -> list[str]:
    leaves: list[str] = []
    for field in fields:
        if field.children:
            leaves.extend(_field_leaves(field.children))
        else:
            leaves.append(field.name)
    return leaves


def _find_matching_brace(text: str) -> int:
    depth = 0
    index = 0
    while index < len(text):
        char = text[index]
        if char == '"':
            end = _scan_quoted(text, index)
            if end < 0:
                return -1
            index = end
            continue
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return index
        index += 1
    return -1


def _parse_array_header(content: str) -> _ArrayHeader | None:
    key: str | None = None
    if content.startswith('"'):
        end = _scan_quoted(content, 0)
        if end < 0:
            return None
        key = _unescape(content[:end])
        start = end
        if not content[start:].startswith("["):
            return None
    else:
        bracket = content.find("[")
        if bracket < 0:
            return None
        prefix = content[:bracket]
        if prefix:
            if prefix != prefix.rstrip(" \t") or prefix.startswith("#"):
                raise ToonError("No space is allowed between a key and its '[' bracket segment.")
            key = _decode_key_text(prefix)
        start = bracket
    close = content.find("]", start)
    if close < 0:
        return None
    inside = content[start + 1 : close]
    keyed = inside.endswith(":")
    if keyed:
        inside = inside[:-1]
    delimiter = ","
    if inside and inside[-1] in ("\t", "|"):
        delimiter = inside[-1]
        inside = inside[:-1]
    if not re.fullmatch(r"0|[1-9][0-9]*", inside):
        return None
    header = _ArrayHeader()
    header.key = key
    header.length = int(inside)
    header.delimiter = delimiter
    header.keyed = keyed
    remainder = content[close + 1 :]
    header.remainder = remainder[1:] if remainder.startswith(":") else ""
    if remainder.startswith("{"):
        fields_end = _find_matching_brace(remainder)
        if fields_end < 0:
            raise ToonError("Unterminated field list.")
        if not remainder[fields_end + 1 :].startswith(":"):
            return None
        header.fields = _parse_fields(remainder[1:fields_end], delimiter)
        header.leaves = _field_leaves(header.fields)
        header.inline = remainder[fields_end + 1 :][1:].strip(" ")
        if header.inline:
            raise ToonError("Nothing may follow ':' on a fields-bearing header.")
        return header
    if not remainder.startswith(":"):
        return None
    header.inline = remainder[1:].strip(" ")
    if keyed:
        raise ToonError("Keyed array headers require a field list.")
    return header


class _Decoder:
    def __init__(
        self,
        *,
        indent: int = DEFAULT_INDENT,
        max_bytes: int = DEFAULT_MAX_BYTES,
        max_lines: int = DEFAULT_MAX_LINES,
        max_depth: int = DEFAULT_MAX_DEPTH,
        max_nodes: int = DEFAULT_MAX_NODES,
        strict: bool = True,
    ) -> None:
        if not isinstance(indent, int) or indent < 1:
            raise ToonError("indent must be a positive integer.")
        if not 1 <= max_depth <= MAX_SUPPORTED_DEPTH:
            raise ToonError(f"max_depth must be between 1 and {MAX_SUPPORTED_DEPTH}.")
        self.indent = indent
        self.max_bytes = max_bytes
        self.max_lines = max_lines
        self.max_depth = max_depth
        self.max_nodes = max_nodes
        self.strict = strict
        self.nodes = 0
        self.lines: list[_Line] = []
        self.blanks: list[int] = []

    # -- input preparation -------------------------------------------------
    def load(self, text: str) -> None:
        if not isinstance(text, str):
            raise ToonError("TOON input must be text.")
        if text.startswith("\ufeff"):
            text = text[1:]
        if "\r" in text.replace("\r\n", "") and text.count("\r") != text.count("\r\n"):
            raise ToonError("Stray carriage returns are not allowed.")
        if len(text.encode("utf-8")) > self.max_bytes:
            raise ToonError(f"TOON input exceeds {self.max_bytes} bytes.")
        raw_lines = text.split("\n")
        if len(raw_lines) > self.max_lines:
            raise ToonError(f"TOON input exceeds {self.max_lines} lines.")
        for number, raw in enumerate(raw_lines, start=1):
            if raw.endswith("\r"):
                raw = raw[:-1]
            line = raw.rstrip(" ")
            if not line:
                self.blanks.append(number)
                continue
            content = line.lstrip(" \t")
            if content.startswith("#"):
                continue
            leading = line[: len(line) - len(content)]
            if "\t" in leading:
                raise ToonError(f"Line {number}: tabs are not allowed for indentation.")
            if len(leading) % self.indent:
                raise ToonError(
                    f"Line {number}: indentation must be a multiple of {self.indent} spaces."
                )
            depth = len(leading) // self.indent
            if depth > self.max_depth:
                raise ToonError(
                    f"Line {number}: depth {depth} exceeds the maximum of {self.max_depth}."
                )
            self.lines.append(_Line(number, depth, content))
        self.blanks.sort()

    def depth_of(self, index: int) -> int:
        return self.lines[index].depth if 0 <= index < len(self.lines) else -1

    def node(self, count: int = 1) -> None:
        self.nodes += count
        if self.nodes > self.max_nodes:
            raise ToonError(f"TOON document exceeds {self.max_nodes} nodes.")

    def no_blank(self, start: int, end: int) -> None:
        """Reject blank lines inside a header span between retained lines."""
        for index in range(max(0, start), min(end, len(self.lines) - 1)):
            low = self.lines[index].number
            high = self.lines[index + 1].number
            position = bisect.bisect_right(self.blanks, low)
            if position < len(self.blanks) and self.blanks[position] < high:
                raise ToonError(
                    f"Line {self.blanks[position]}: blank lines are not allowed inside a header span."
                )

    # -- entry point --------------------------------------------------------
    def decode(self, text: str) -> Any:
        self.load(text)
        if not self.lines:
            return {}
        first = self.lines[0]
        if first.depth != 0:
            raise ToonError(f"Line {first.number}: the root value must start at depth 0.")
        if first.content == "[]":
            if len(self.lines) > 1:
                raise ToonError(f"Line {self.lines[1].number}: unexpected content after a root empty array.")
            return []
        if _looks_like_header(first.content):
            header = _parse_array_header(first.content)
            if header is None:
                raise ToonError(f"Line {first.number}: malformed array header.")
            if header.key is None:
                value, index = self.decode_array(header, 0, 0)
                self.ensure_finished(index)
                return value
            value, index = self.decode_object(0, 0)
            self.ensure_finished(index)
            return value
        if _parse_key_value(first.content) is not None:
            value, index = self.decode_object(0, 0)
            self.ensure_finished(index)
            return value
        if len(self.lines) == 1:
            return self.parse_token(first.content, at_root=True)
        raise ToonError(f"Line {first.number}: unexpected root structure.")

    def ensure_finished(self, index: int) -> None:
        if index < len(self.lines):
            raise ToonError(f"Line {self.lines[index].number}: unexpected trailing content.")

    # -- objects ------------------------------------------------------------
    def decode_object(self, depth: int, start: int) -> tuple[dict[str, Any], int]:
        result: dict[str, Any] = {}
        index = start
        while index < len(self.lines):
            line = self.lines[index]
            if line.depth < depth:
                break
            if line.depth > depth:
                raise ToonError(f"Line {line.number}: unexpected indentation (expected depth {depth}).")
            if _looks_like_header(line.content):
                header = _parse_array_header(line.content)
                if header is None:
                    raise ToonError(f"Line {line.number}: malformed array header.")
                if header.key is None:
                    raise ToonError(f"Line {line.number}: a keyless array header cannot appear here.")
                if header.key in result:
                    raise ToonError(f"Line {line.number}: duplicate key {header.key!r}.")
                value, index = self.decode_array(header, depth, index)
                result[header.key] = value
                continue
            parsed = _parse_key_value(line.content)
            if parsed is None:
                raise ToonError(f"Line {line.number}: expected a 'key: value' entry.")
            key, remainder = parsed
            if key in result:
                raise ToonError(f"Line {line.number}: duplicate key {key!r}.")
            self.node()
            index += 1
            if remainder == "[]" and _bracket_at(line.content) < 0:
                result[key] = []
                continue
            if remainder == "":
                if self.depth_of(index) == depth + 1:
                    child, index = self.decode_object(depth + 1, index)
                    result[key] = child
                    self.no_blank(index - 1, index)
                else:
                    result[key] = {}
                continue
            result[key] = self.parse_token(remainder)
        return result, index

    # -- arrays -------------------------------------------------------------
    def decode_array(self, header: _ArrayHeader, depth: int, index: int) -> tuple[Any, int]:
        self.node()
        if self.strict and header.length > self.max_nodes:
            raise ToonError(f"Declared length {header.length} exceeds the node budget.")
        if header.keyed:
            return self.decode_keyed(header, depth, index)
        if header.fields is not None:
            return self.decode_tabular(header, depth, index)
        if header.length == 0:
            if self.depth_of(index + 1) > depth:
                raise ToonError(f"Line {self.lines[index].number}: an empty array cannot have rows.")
            return [], index + 1
        if header.inline and header.inline.strip(" "):
            values = self.split_row(header.inline, header.delimiter)
            self.check_count(len(values), header.length, f"inline array on line {self.lines[index].number}")
            self.no_blank(index, index + 1)
            return [self.parse_token(token) for token in values], index + 1
        # §10: items are at depth + 1, except when a list-item-owned keyless
        # header places them on the line after the hyphen at a deeper depth.
        next_depth = self.depth_of(index + 1)
        if header.inline is not None and not header.inline.strip(" ") and next_depth > depth + 1:
            return self.decode_list_items(header, depth, index + 1, item_depth=next_depth)
        return self.decode_list_items(header, depth, index + 1)

    def check_count(self, found: int, declared: int, where: str) -> None:
        if found == declared or not self.strict:
            return
        raise ToonError(f"{where} declares {declared} entries but contains {found}.")

    def decode_tabular(
        self, header: _ArrayHeader, depth: int, index: int, *, row_depth: int | None = None
    ) -> tuple[list[Any], int]:
        row_depth = depth + 1 if row_depth is None else row_depth
        cursor = index + 1
        leaves = header.leaves
        rows: list[Any] = []
        if header.length == 0:
            if self.depth_of(cursor) == row_depth:
                raise ToonError(f"Line {self.lines[index].number}: a zero-row header cannot have rows.")
            return [], cursor
        while self.depth_of(cursor) == row_depth:
            line = self.lines[cursor]
            if line.content == "-" or line.content.startswith("- "):
                raise ToonError(f"Line {line.number}: expected a tabular row, found a list item.")
            if _find_unquoted(line.content, ":") >= 0:
                raise ToonError(f"Line {line.number}: tabular rows cannot contain an unquoted colon.")
            cells = self.split_row(line.content, header.delimiter)
            if len(cells) != len(leaves):
                raise ToonError(
                    f"Line {line.number}: row has {len(cells)} cells but the header declares {len(leaves)} fields."
                )
            self.node()
            rows.append(self.build_row(header.fields or [], cells))
            self.no_blank(cursor - 1, cursor)
            cursor += 1
        self.check_count(len(rows), header.length, f"header on line {self.lines[index].number}")
        return rows, cursor

    def decode_keyed(
        self, header: _ArrayHeader, depth: int, index: int, *, row_depth: int | None = None
    ) -> tuple[dict[str, Any], int]:
        if header.fields is None:
            raise ToonError(f"Line {self.lines[index].number}: keyed headers require a field list.")
        row_depth = depth + 1 if row_depth is None else row_depth
        cursor = index + 1
        result: dict[str, Any] = {}
        if header.length == 0:
            if self.depth_of(cursor) == row_depth:
                raise ToonError(f"Line {self.lines[index].number}: a zero-entry header cannot have entries.")
            return {}, cursor
        while self.depth_of(cursor) == row_depth:
            line = self.lines[cursor]
            parsed = _parse_key_value(line.content)
            if parsed is None or parsed[1] == "":
                raise ToonError(f"Line {line.number}: keyed rows require 'entrykey: cell,cell'.")
            entry_key, remainder = parsed
            if entry_key in result:
                raise ToonError(f"Line {line.number}: duplicate keyed entry {entry_key!r}.")
            if _find_unquoted(remainder, ":") >= 0:
                raise ToonError(f"Line {line.number}: keyed rows cannot contain an unquoted colon.")
            cells = self.split_row(remainder, header.delimiter)
            if len(cells) != len(header.leaves):
                raise ToonError(
                    f"Line {line.number}: keyed row has {len(cells)} cells but the header declares "
                    f"{len(header.leaves)} fields."
                )
            self.node()
            result[entry_key] = self.build_row(header.fields, cells)
            self.no_blank(cursor - 1, cursor)
            cursor += 1
        self.check_count(len(result), header.length, f"header on line {self.lines[index].number}")
        return result, cursor

    def decode_list_items(
        self, header: _ArrayHeader, depth: int, start: int, *, item_depth: int | None = None
    ) -> tuple[list[Any], int]:
        items: list[Any] = []
        cursor = start
        item_depth = depth + 1 if item_depth is None else item_depth
        if not (self.depth_of(cursor) == item_depth and self._is_list_line(self.lines[cursor])):
            if self.strict:
                raise ToonError(
                    f"Line {self.lines[start - 1].number}: header declares {header.length} items but no list follows."
                )
            return [], start
        while self.depth_of(cursor) == item_depth:
            line = self.lines[cursor]
            if not self._is_list_line(line):
                raise ToonError(f"Line {line.number}: expected a list item starting with '-'.")
            if line.content == "-":
                self.node()
                items.append({})
                self.no_blank(cursor - 1, cursor)
                cursor += 1
                continue
            value, cursor = self.list_item(line.content[2:], item_depth, cursor)
            items.append(value)
            self.no_blank(cursor - 1, cursor)
        self.check_count(len(items), header.length, f"header on line {self.lines[start - 1].number}")
        return items, cursor

    @staticmethod
    def _is_list_line(line: _Line) -> bool:
        return line.content == "-" or line.content.startswith("- ")

    def list_item(self, body: str, item_depth: int, cursor: int) -> tuple[Any, int]:
        """Decode one list item; ``item_depth`` is the depth of its hyphen line."""
        self.node()
        line_number = self.lines[cursor].number
        if body == "[]":
            return [], cursor + 1
        header = None
        if _looks_like_header(body):
            header = _parse_array_header(body)
            if header is None:
                raise ToonError(f"Line {line_number}: malformed array header in list item.")
        if header is not None and header.key is None:
            if header.fields is not None:
                raise ToonError(
                    f"Line {line_number}: a keyless fields-bearing header is valid only at the root."
                )
            items, cursor = self.decode_array(header, item_depth, cursor)
            return items, self.merge_item_fields(item_depth, cursor, {}, line_number)
        if header is not None and header.key is not None:
            # Keyed first field on the hyphen line opens a scope at depth d+2 (§10).
            scope_depth = item_depth + 1
            child: Any
            if header.keyed:
                if header.length > self.max_nodes:
                    raise ToonError(f"Declared length {header.length} exceeds the node budget.")
                child, cursor = self.decode_keyed(header, scope_depth, cursor, row_depth=item_depth + 2)
            elif header.fields is not None:
                child, cursor = self.decode_tabular(header, scope_depth, cursor, row_depth=item_depth + 2)
            else:
                child, cursor = self.decode_array(header, item_depth + 1, cursor)
            scope = {header.key: child}
            return scope, self.merge_item_fields(item_depth, cursor, scope, line_number)
        parsed = _parse_key_value(body)
        if parsed is None:
            return self.parse_token(body), cursor + 1
        key, remainder = parsed
        if remainder == "":
            value: dict[str, Any] = {}
            if self.depth_of(cursor + 1) == item_depth + 2:
                child, cursor = self.decode_object(item_depth + 2, cursor + 1)
                value[key] = child
            else:
                value[key] = {}
                cursor += 1
            return value, self.merge_item_fields(item_depth, cursor, value, line_number)
        if remainder == "[]":
            value = {key: []}
        else:
            value = {key: self.parse_token(remainder)}
        cursor += 1
        return value, self.merge_item_fields(item_depth, cursor, value, line_number)

    def merge_item_fields(
        self, item_depth: int, cursor: int, item: dict[str, Any], line_number: int
    ) -> int:
        if self.depth_of(cursor) == item_depth + 1:
            extra, cursor = self.decode_object(item_depth + 1, cursor)
            for key in extra:
                if key in item:
                    raise ToonError(f"Line {line_number}: duplicate item field {key!r}.")
            item.update(extra)
        return cursor

    # -- tokens -------------------------------------------------------------
    def split_row(self, text: str, delimiter: str) -> list[str]:
        if text == "":
            return []
        tokens: list[str] = []
        current: list[str] = []
        quoted = False
        escaped = False
        for char in text:
            if quoted:
                current.append(char)
                if escaped:
                    escaped = False
                elif char == "\\":
                    escaped = True
                elif char == '"':
                    quoted = False
                continue
            if char == '"':
                quoted = True
                current.append(char)
                continue
            if char == delimiter:
                tokens.append("".join(current))
                current = []
                continue
            current.append(char)
        if quoted:
            raise ToonError("Unterminated quoted string in a delimited row.")
        tokens.append("".join(current))
        return [token.strip(" ") for token in tokens]

    def parse_token(self, token: str, *, at_root: bool = False) -> Any:
        text = token.strip(" ")
        if text.startswith('"'):
            return _unescape(text)
        if text == "true":
            return True
        if text == "false":
            return False
        if text == "null":
            return None
        if _NUMBER_RE.fullmatch(text):
            # Lossless JSON typing: a token with a fraction or exponent produces a
            # float, so 1.0 stays 1.0 (distinct from 1 for digests). Studio's
            # encoder always emits integral floats as "1", so canonical TOON still
            # round-trips losslessly; the accepted grammar is a strict superset.
            if "." in text or "e" in text or "E" in text:
                return float(text)
            return int(text)
        if at_root and text == "":
            return ""
        return text

    # -- rows ---------------------------------------------------------------
    def build_row(self, fields: Sequence[_FieldNode], cells: Sequence[str]) -> Any:
        position = 0
        result: dict[str, Any] = {}

        def build(nodes: Sequence[_FieldNode], container: dict[str, Any]) -> None:
            nonlocal position
            for node in nodes:
                if node.children:
                    child: dict[str, Any] = {}
                    build(node.children, child)
                    container[node.name] = child
                else:
                    if position >= len(cells):
                        raise ToonError("Row is missing cells for declared fields.")
                    container[node.name] = self.parse_token(cells[position])
                    position += 1

        build(fields, result)
        return result


def _bracket_at(content: str) -> int:
    """Index of the header '[' in key position, or -1 when none is present."""
    if content.startswith("["):
        return 0
    colon = _find_unquoted(content, ":")
    if content.startswith('"'):
        end = _scan_quoted(content, 0)
        if end < 0:
            return -1
        if colon >= 0 and end > colon:
            return -1
        return end if content[end : end + 1] == "[" else -1
    bracket = content.find("[")
    if bracket < 0 or (colon >= 0 and bracket > colon):
        return -1
    return bracket


def _looks_like_header(content: str) -> bool:
    return _bracket_at(content) >= 0 and "]" in content


def decode(
    text: str,
    *,
    indent: int = DEFAULT_INDENT,
    max_bytes: int = DEFAULT_MAX_BYTES,
    max_lines: int = DEFAULT_MAX_LINES,
    max_depth: int = DEFAULT_MAX_DEPTH,
    max_nodes: int = DEFAULT_MAX_NODES,
    strict: bool = True,
) -> Any:
    """Decode TOON text into plain JSON-model values."""
    return _Decoder(
        indent=indent,
        max_bytes=max_bytes,
        max_lines=max_lines,
        max_depth=max_depth,
        max_nodes=max_nodes,
        strict=strict,
    ).decode(text)


loads = decode


def to_json(text: str, **kwargs: Any) -> str:
    """Decode TOON and return JSON text with insertion order preserved."""
    return json.dumps(decode(text, **kwargs), ensure_ascii=False)


def round_trip(value: Any, **kwargs: Any) -> Any:
    """Encode then decode a value; useful for contract self-checks."""
    return decode(encode(value, indent=kwargs.get("indent", DEFAULT_INDENT)), **kwargs)
