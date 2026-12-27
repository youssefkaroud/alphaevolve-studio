"""Shared parsing rules for Studio service and provider URLs.

The provider and ledger have different loopback policies, but they must agree
on the syntax they accept. This module owns that common boundary: HTTP(S),
no user information, no query or fragment (including empty ones), and a valid
explicit port. Callers retain their own loopback and error-type policy.
"""

from __future__ import annotations

import dataclasses
from typing import Any
from urllib.parse import urlsplit

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


class URLValidationError(ValueError):
    """A URL violates the common, language-neutral parsing boundary."""


@dataclasses.dataclass(frozen=True)
class URLParts:
    """The parsed facts needed by provider and ledger policy checks."""

    text: str
    scheme: str
    host: str
    port: int | None
    loopback: bool


def parse_service_url(
    raw: Any,
    *,
    field: str = "baseUrl",
    max_length: int | None = 300,
    strip: bool = False,
    rstrip_slash: bool = False,
    localhost_subdomains: bool = False,
) -> URLParts:
    """Parse and validate the common service-URL contract.

    ``strip``/``rstrip_slash`` preserve the provider's existing normalization;
    the ledger uses the defaults and therefore returns its input unchanged.
    No credentials or secret values are included in an error message.
    """
    if not isinstance(raw, str):
        raise URLValidationError(f"{field} must be an http(s) URL.")
    text = raw.strip() if strip else raw
    if rstrip_slash:
        text = text.rstrip("/")
    if not text:
        raise URLValidationError(f"{field} must be a non-empty http(s) URL.")
    if max_length is not None and len(text) > max_length:
        raise URLValidationError(f"{field} must be an http(s) URL of at most {max_length} characters.")
    if any(char.isspace() or ord(char) < 32 or char in "\"'<>\\" for char in text):
        raise URLValidationError(f"{field} must not contain whitespace, control, or unsafe characters.")
    try:
        parts = urlsplit(text)
    except ValueError as exc:
        raise URLValidationError(f"{field} is not a valid URL.") from exc
    try:
        port = parts.port
    except ValueError as exc:
        raise URLValidationError(f"{field} has an invalid port.") from exc
    try:
        hostname = parts.hostname
    except ValueError as exc:
        raise URLValidationError(f"{field} is not a valid URL.") from exc
    if parts.scheme not in ("http", "https") or not hostname:
        raise URLValidationError(f"{field} must be an http(s) URL with a host.")
    # urlsplit represents an empty query/fragment as an empty string, so also
    # inspect the delimiters themselves. Empty user info is rejected as well.
    if (
        parts.username is not None
        or parts.password is not None
        or "?" in text
        or "#" in text
        or parts.query
        or parts.fragment
    ):
        raise URLValidationError(f"{field} must not contain credentials, a query, or a fragment.")
    # A trailing colon is an explicitly empty port, not an omitted port.
    if parts.netloc.endswith(":") or (port is not None and not 1 <= port <= 65535):
        raise URLValidationError(f"{field} has an invalid port.")
    host = hostname.lower()
    return URLParts(
        text=text,
        scheme=parts.scheme,
        host=host,
        port=port,
        loopback=host in LOOPBACK_HOSTS or (localhost_subdomains and host.endswith(".localhost")),
    )
