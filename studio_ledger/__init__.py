"""Offline-first score, server-health, and council ledger for AlphaEvolve Studio.

The ledger records provenance-bound observations. It never executes candidate
code, never accepts provider credentials, and never promotes untrusted
candidate-reported scores into verified rankings.
"""

from .domain import (
    COUNCIL_MODES,
    COUNCIL_VERDICTS,
    DIRECTIONS,
    RUN_KINDS,
    RUN_STATUSES,
    SEAT_IDS,
    SERVER_KINDS,
    SERVER_STATUSES,
    SUBJECT_KINDS,
    TRUST_TIERS,
    TRUST_TIER_RULES,
    CredentialRejectedError,
    DomainInvariantError,
    IdempotencyConflictError,
    LedgerConflictError,
    LedgerError,
    LedgerNotFoundError,
    LedgerPayloadTooLargeError,
    ReferenceNotFoundError,
    UnsupportedMediaTypeError,
    canonical_json,
    object_sha256,
)
from .store import DEFAULT_LEDGER_ENV, LedgerStore, resolve_ledger_path

__all__ = [
    "COUNCIL_MODES",
    "COUNCIL_VERDICTS",
    "DIRECTIONS",
    "RUN_KINDS",
    "RUN_STATUSES",
    "SEAT_IDS",
    "SERVER_KINDS",
    "SERVER_STATUSES",
    "SUBJECT_KINDS",
    "TRUST_TIERS",
    "TRUST_TIER_RULES",
    "CredentialRejectedError",
    "DomainInvariantError",
    "IdempotencyConflictError",
    "LedgerConflictError",
    "LedgerError",
    "LedgerNotFoundError",
    "LedgerPayloadTooLargeError",
    "ReferenceNotFoundError",
    "UnsupportedMediaTypeError",
    "DEFAULT_LEDGER_ENV",
    "LedgerStore",
    "resolve_ledger_path",
    "canonical_json",
    "object_sha256",
]
