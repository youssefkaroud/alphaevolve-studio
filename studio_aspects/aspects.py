"""Concrete around-aspects for Studio's cross-cutting safety and audit rules."""

from __future__ import annotations

import hashlib
import json
import math
import time
from collections.abc import Callable, Mapping
from typing import Any

from .core import Aspect, JoinPoint
from .credentials import CREDENTIAL_TEXT_RE, is_forbidden_key

DEFAULT_MAX_DEPTH = 24
DEFAULT_MAX_ITEMS = 50_000
DEFAULT_MAX_TEXT_BYTES = 240_000


class AspectBoundaryError(ValueError):
    """Safe boundary rejection; never embeds rejected secret values."""

    status = 400
    code = "invalid_request"

    def __init__(
        self,
        message: str,
        *,
        status: int | None = None,
        code: str | None = None,
    ) -> None:
        super().__init__(message)
        if status is not None:
            self.status = status
        if code is not None:
            self.code = code


def _canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def object_digest(value: Any) -> str:
    return hashlib.sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _is_json_model(value: Any) -> bool:
    if value is None or isinstance(value, (str, bool, int)):
        return True
    if isinstance(value, float):
        return math.isfinite(value)
    if isinstance(value, Mapping):
        return all(isinstance(key, str) and _is_json_model(item) for key, item in value.items())
    if isinstance(value, (list, tuple)):
        return all(_is_json_model(item) for item in value)
    return False


def inspect_payload(
    value: Any,
    *,
    path: str = "request",
    max_depth: int = DEFAULT_MAX_DEPTH,
    max_items: int = DEFAULT_MAX_ITEMS,
    max_text_bytes: int = DEFAULT_MAX_TEXT_BYTES,
    check_credentials: bool = True,
) -> dict[str, int]:
    """Iterative budget + credential walk shared by aspects (no recursion blowup)."""
    stack: list[tuple[Any, str, int]] = [(value, path, 0)]
    seen = 0
    max_seen_depth = 0
    while stack:
        node, location, depth = stack.pop()
        seen += 1
        if seen > max_items:
            raise AspectBoundaryError(
                f"{path} exceeds the local container limit ({max_items}).",
                status=413,
                code="payload_too_large",
            )
        if depth > max_depth:
            raise AspectBoundaryError(
                f"{location} exceeds the maximum nesting depth ({max_depth}).",
                status=413,
                code="payload_too_large",
            )
        max_seen_depth = max(max_seen_depth, depth)
        if isinstance(node, Mapping):
            for key, item in node.items():
                if not isinstance(key, str):
                    raise AspectBoundaryError(f"{location} object keys must be strings.")
                if check_credentials and is_forbidden_key(key):
                    raise AspectBoundaryError(
                        f"{location} contains a credential or command field ({key}); "
                        "remove it before sending.",
                        status=400,
                        code="credential_rejected",
                    )
                stack.append((item, f"{location}.{key}", depth + 1))
        elif isinstance(node, (list, tuple)):
            for index in range(len(node) - 1, -1, -1):
                stack.append((node[index], f"{location}[{index}]", depth + 1))
        elif isinstance(node, str):
            if len(node.encode("utf-8")) > max_text_bytes:
                raise AspectBoundaryError(
                    f"{location} exceeds the local text size limit.",
                    status=413,
                    code="payload_too_large",
                )
            if check_credentials and CREDENTIAL_TEXT_RE.search(node):
                raise AspectBoundaryError(
                    f"{location} contains credential-like text; remove secrets before recording.",
                    status=400,
                    code="credential_rejected",
                )
    return {"items": seen, "maxDepth": max_seen_depth}


def _payload_label(jp: JoinPoint) -> str:
    raw = jp.metadata.get("payloadPath") if isinstance(jp.metadata, Mapping) else None
    return raw if isinstance(raw, str) and raw else jp.point_id


def _readiness_check(jp: JoinPoint) -> Mapping[str, Any] | None:
    provider = jp.metadata.get("readiness") if isinstance(jp.metadata, Mapping) else None
    if callable(provider):
        value = provider()
        return value if isinstance(value, Mapping) else None
    if isinstance(provider, Mapping):
        return provider
    return None


def ReadinessSafetyAspect(  # noqa: N802 - aspect factory named after the aspect
    *,
    pointcut: tuple[str, ...] = ("runner.live", "runner.evaluate", "council.ingest"),
    order: int = 50,
) -> Aspect:
    """Fail closed before live runs and re-assert advisory safety after council ingest."""

    def around(jp: JoinPoint, proceed: Callable[[], Any]) -> Any:
        readiness = _readiness_check(jp)
        if jp.point_id in ("runner.live", "runner.evaluate"):
            if readiness is None or not bool(readiness.get("executionAllowed")):
                raise AspectBoundaryError(
                    "Candidate execution is blocked by the Studio readiness gate; "
                    "no candidate code or model call was started.",
                    status=422,
                    code="domain_invariant_violation",
                )
            if jp.metadata.get("requiresConsent") and jp.metadata.get("consent") is not True:
                raise AspectBoundaryError(
                    "Live model calls require explicit per-run consent (--allow-paid-model-calls)."
                )
            return proceed()

        result = proceed()
        if readiness is None:
            return result
        if isinstance(result, Mapping) and isinstance(result.get("transcript"), Mapping):
            transcript = result["transcript"]
            synthesis = transcript.get("synthesis") if isinstance(transcript.get("synthesis"), Mapping) else {}
            safety = transcript.get("safety") if isinstance(transcript.get("safety"), Mapping) else {}
            real_allowed = bool(readiness.get("executionAllowed"))
            if safety.get("executionAllowed") is not real_allowed:
                raise AspectBoundaryError(
                    "Validated transcript safety does not mirror live readiness.",
                    status=422,
                    code="domain_invariant_violation",
                )
            if (
                safety.get("candidateCodeExecuted") is not False
                or safety.get("quantumHardwareUsed") is not False
                or synthesis.get("consensusIsAdvisory") is not True
            ):
                raise AspectBoundaryError(
                    "Council output must remain advisory and cannot certify candidate or QPU execution.",
                    status=422,
                    code="domain_invariant_violation",
                )
            if (
                transcript.get("intent") == "candidate_execution"
                and not real_allowed
                and synthesis.get("verdict") != "blocked"
            ):
                raise AspectBoundaryError(
                    "candidate_execution must be blocked while readiness gates are closed.",
                    status=422,
                    code="domain_invariant_violation",
                )
        return result

    return Aspect(
        aspect_id="safety.readiness",
        pointcut=pointcut,
        order=order,
        around=around,
        description="Fail-closed execution gate and live-readiness mirror for advisory council output.",
    )


def CredentialBoundaryAspect(  # noqa: N802
    *,
    pointcut: tuple[str, ...] = (
        "boundary.*",
        "studio_api.*",
        "council.*",
        "request_optimizer.*",
        "runner.*",
    ),
    order: int = 100,
) -> Aspect:
    def around(jp: JoinPoint, proceed: Callable[[], Any]) -> Any:
        if jp.inspect_payload:
            inspect_payload(
                jp.payload,
                path=_payload_label(jp),
                max_depth=int(jp.metadata.get("maxDepth", DEFAULT_MAX_DEPTH)),
                max_items=int(jp.metadata.get("maxItems", DEFAULT_MAX_ITEMS)),
                max_text_bytes=int(jp.metadata.get("maxTextBytes", DEFAULT_MAX_TEXT_BYTES)),
                check_credentials=True,
            )
        return proceed()

    return Aspect(
        aspect_id="boundary.credentials",
        pointcut=pointcut,
        order=order,
        around=around,
        description="Rejects credential/command fields and known secret text without echoing values.",
    )


def PayloadBudgetAspect(  # noqa: N802
    *,
    pointcut: tuple[str, ...] = ("boundary.*", "studio_api.*", "council.*"),
    order: int = 200,
) -> Aspect:
    def around(jp: JoinPoint, proceed: Callable[[], Any]) -> Any:
        if jp.inspect_payload:
            stats = inspect_payload(
                jp.payload,
                path=_payload_label(jp),
                max_depth=int(jp.metadata.get("maxDepth", DEFAULT_MAX_DEPTH)),
                max_items=int(jp.metadata.get("maxItems", DEFAULT_MAX_ITEMS)),
                max_text_bytes=int(jp.metadata.get("maxTextBytes", DEFAULT_MAX_TEXT_BYTES)),
                check_credentials=False,
            )
            max_total = int(jp.metadata.get("maxCanonicalBytes", 0) or 0)
            if max_total > 0 and _is_json_model(jp.payload):
                encoded = len(_canonical_json(jp.payload).encode("utf-8"))
                if encoded > max_total:
                    raise AspectBoundaryError(
                        f"{_payload_label(jp)} exceeds {max_total} canonical bytes.",
                        status=413,
                        code="payload_too_large",
                    )
                stats["canonicalBytes"] = encoded
            jp.context["budget"] = stats
        return proceed()

    return Aspect(
        aspect_id="boundary.payload-budget",
        pointcut=pointcut,
        order=order,
        around=around,
        description="Bounds nesting depth, node count, text bytes, and canonical document bytes.",
    )


def ProvenanceAspect(  # noqa: N802
    *,
    pointcut: tuple[str, ...] = ("studio_api.*", "council.*"),
    order: int = 300,
) -> Aspect:
    def around(jp: JoinPoint, proceed: Callable[[], Any]) -> Any:
        record: dict[str, str] = {}
        if jp.inspect_payload and _is_json_model(jp.payload):
            try:
                record["inputSha256"] = object_digest(jp.payload)
            except (TypeError, ValueError):
                pass
        result = proceed()
        if _is_json_model(result):
            try:
                record["resultSha256"] = object_digest(result)
            except (TypeError, ValueError):
                pass
        if record:
            record["basis"] = "canonical-json-sha256"
            jp.context["provenance"] = record
        return result

    return Aspect(
        aspect_id="audit.provenance",
        pointcut=pointcut,
        order=order,
        around=around,
        description="Binds inputs/results by canonical JSON SHA-256 independent of JSON, TOON, or XML wire form.",
    )


def TimingAspect(  # noqa: N802
    *,
    pointcut: tuple[str, ...] = ("*", "*.*"),
    order: int = 400,
) -> Aspect:
    def around(jp: JoinPoint, proceed: Callable[[], Any]) -> Any:
        started = time.perf_counter_ns()
        try:
            return proceed()
        finally:
            elapsed_ms = max(0, (time.perf_counter_ns() - started + 500_000) // 1_000_000)
            jp.context["timing"] = {"durationMs": int(elapsed_ms), "clock": "monotonic"}

    return Aspect(
        aspect_id="telemetry.timing",
        pointcut=pointcut,
        order=order,
        around=around,
        description="Monotonic durationMs recorded for every advised call, including failures.",
    )
