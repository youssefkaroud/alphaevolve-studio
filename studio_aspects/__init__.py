"""Aspect-oriented cross-cutting boundaries for AlphaEvolve Studio.

Domain logic (solvers, council seats, ledger rules, codecs) stays focused on
its own decision. Concerns that cut across CLI, REST bridge, codecs, and the
runner live here as ordered around-advice woven at explicit join points:

- ``safety.readiness`` (order 50): fail-closed execution and advisory safety;
- ``boundary.credentials`` (order 100): secret-field/text rejection, no echo;
- ``boundary.payload-budget`` (order 200): depth, item, text, and byte caps;
- ``audit.provenance`` (order 300): canonical-JSON SHA-256 input/output binds;
- ``telemetry.timing`` (order 400): monotonic elapsed milliseconds.

No aspect logs argument values, opens readiness gates, or promotes advisory
council output into a verified or rankable score.
"""

from __future__ import annotations

from .aspects import (
    AspectBoundaryError,
    CredentialBoundaryAspect,
    PayloadBudgetAspect,
    ProvenanceAspect,
    ReadinessSafetyAspect,
    TimingAspect,
)
from .core import Aspect, AspectWeaver, JoinPoint
from .credentials import (
    CREDENTIAL_ENV_EXACT,
    CREDENTIAL_ENV_SUFFIXES,
    CREDENTIAL_TEXT_PATTERN_PARTS,
    CREDENTIAL_TEXT_RE,
    FORBIDDEN_KEYS,
    PROVIDER_KEY_ENV_VARS,
    is_credential_env_name,
    normalized_key,
    scrub_environment,
)
from .registry import default_weaver, weave

__all__ = [
    "Aspect",
    "AspectBoundaryError",
    "AspectWeaver",
    "CREDENTIAL_ENV_EXACT",
    "CREDENTIAL_ENV_SUFFIXES",
    "CREDENTIAL_TEXT_PATTERN_PARTS",
    "CREDENTIAL_TEXT_RE",
    "CredentialBoundaryAspect",
    "FORBIDDEN_KEYS",
    "JoinPoint",
    "PROVIDER_KEY_ENV_VARS",
    "PayloadBudgetAspect",
    "ProvenanceAspect",
    "ReadinessSafetyAspect",
    "TimingAspect",
    "default_weaver",
    "is_credential_env_name",
    "normalized_key",
    "scrub_environment",
    "weave",
]
