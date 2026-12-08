"""Pure domain rules for Studio's score, server-health, and council records.

Boundary adapters (CLI, stdlib Java REST facade, Spring Boot sidecar) validate
raw input with these rules and pass normalized mappings to storage. Rankings
are separated by trust tier: advisory council votes and untrusted candidate
claims are stored for audit, never ranked as benchmark results.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from typing import Any, Mapping
from urllib.parse import urlsplit

SERVER_KINDS = ("local_workbench", "spring_score_service", "upstream_runner", "external")
SERVER_STATUSES = ("online", "degraded", "offline", "unknown")
RUN_KINDS = (
    "solve",
    "validate",
    "request_preview",
    "council",
    "health_check",
    "gated_evaluation",
    "score_record",
)
RUN_STATUSES = ("ok", "blocked", "error", "partial")
SUBJECT_KINDS = ("model", "solver", "candidate", "baseline", "council")
DIRECTIONS = ("maximize", "minimize")
TRUST_TIERS = (
    "exact_classical",
    "trusted_rescore",
    "local_simulator",
    "classical_heuristic",
    "advisory_council",
    "untrusted_candidate_claim",
)
TRUST_TIER_RULES: dict[str, dict[str, Any]] = {
    "exact_classical": {
        "verified": True,
        "rankable": True,
        "allowsCandidateExecution": False,
        "requiresScorerHash": False,
        "description": "Exhaustive or exact classical reference on the declared bounded instance.",
    },
    "trusted_rescore": {
        "verified": True,
        "rankable": True,
        "allowsCandidateExecution": True,
        "requiresScorerHash": True,
        "description": "Independent controller-side rescore bound to a trusted scorer hash.",
    },
    "local_simulator": {
        "verified": False,
        "rankable": True,
        "allowsCandidateExecution": False,
        "requiresScorerHash": False,
        "description": "Local classical CPU simulation (for example p=1 statevector QAOA); diagnostic only.",
    },
    "classical_heuristic": {
        "verified": False,
        "rankable": True,
        "allowsCandidateExecution": False,
        "requiresScorerHash": False,
        "description": "Classical heuristic search result on a declared instance; diagnostic only.",
    },
    "advisory_council": {
        "verified": False,
        "rankable": False,
        "allowsCandidateExecution": False,
        "requiresScorerHash": False,
        "description": "Advisory council assessment; never a model or solver benchmark.",
    },
    "untrusted_candidate_claim": {
        "verified": False,
        "rankable": False,
        "allowsCandidateExecution": True,
        "requiresScorerHash": False,
        "description": "Score claimed by candidate-controlled output; retained for audit, never promoted.",
    },
}
COUNCIL_MODES = ("offline_deterministic", "single_model_transcript")
COUNCIL_VERDICTS = ("approve_local", "revise", "blocked", "abstain")
SEAT_IDS = ("conductor", "explorer", "scientist", "critic", "arbiter")

MAX_ABS_SCORE = 1e150
MAX_DURATION_MS = 86_400_000
MAX_RUN_COUNT = 100_000
MAX_EVALUATIONS = 10**12
MAX_LIMIT = 200
DEFAULT_LIMIT = 50
MAX_TRANSCRIPT_BYTES = 240_000

_SLUG_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}")
_TASK_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")
_METRIC_RE = re.compile(r"[a-z][a-z0-9_]{0,63}")
_IDEMPOTENCY_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{7,127}")
_SHA256_RE = re.compile(r"[0-9a-f]{64}")
_UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
_CODE_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")

_CREDENTIAL_TEXT_RE = re.compile(
    "|".join(
        [
            r"AIza[0-9A-Za-z_-]{20,}",
            r"sk-[0-9A-Za-z_-]{20,}",
            r"ghp_[0-9A-Za-z]{20,}",
            r"github_pat_[0-9A-Za-z_]{20,}",
            r"xox[baprs]-[0-9A-Za-z-]{10,}",
            r"AKIA[0-9A-Z]{16}",
            r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----",
            r"(?:GEMINI|GOOGLE|OPENAI|ANTHROPIC|SUPABASE)_API_KEY[ ]*[:=][ ]*[^ ,;\s]{8,}",
            r"postgres(?:ql)?://[^\s/:@]{1,128}:[^\s/@]{1,256}@",
        ]
    ),
    re.IGNORECASE,
)
_FORBIDDEN_KEYS = {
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

LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


class LedgerError(ValueError):
    """Base boundary error; messages are safe to return without echoing input values."""

    status = 400
    code = "invalid_request"


class CredentialRejectedError(LedgerError):
    status = 400
    code = "credential_rejected"


class LedgerPayloadTooLargeError(LedgerError):
    status = 413
    code = "payload_too_large"


class DomainInvariantError(LedgerError):
    status = 422
    code = "domain_invariant_violation"


class ReferenceNotFoundError(LedgerError):
    status = 422
    code = "unknown_reference"


class LedgerNotFoundError(LedgerError):
    status = 404
    code = "not_found"


class LedgerConflictError(LedgerError):
    status = 409
    code = "conflict"


class IdempotencyConflictError(LedgerConflictError):
    code = "idempotency_conflict"


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def object_sha256(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def guard_payload(value: Any, *, path: str = "request") -> None:
    """Reject credential-bearing field names and common secret patterns recursively."""
    if isinstance(value, Mapping):
        for key, item in value.items():
            normalized = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", str(key)).lower()
            if str(key).lower() in _FORBIDDEN_KEYS or normalized in _FORBIDDEN_KEYS:
                raise CredentialRejectedError(
                    f"{path} contains a credential or command field ({key}); remove it before sending."
                )
            guard_payload(item, path=f"{path}.{key}")
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            guard_payload(item, path=f"{path}[{index}]")
    elif isinstance(value, str):
        if len(value.encode("utf-8")) > MAX_TRANSCRIPT_BYTES:
            raise LedgerPayloadTooLargeError(f"{path} exceeds the local text size limit.")
        if _CREDENTIAL_TEXT_RE.search(value):
            raise CredentialRejectedError(
                f"{path} contains credential-like text; remove secrets before recording."
            )


def require_object(raw: Any, label: str) -> Mapping[str, Any]:
    if not isinstance(raw, Mapping):
        raise LedgerError(f"{label} must be a JSON object.")
    return raw


def check_fields(
    raw: Mapping[str, Any],
    *,
    allowed: tuple[str, ...] | set[str],
    required: tuple[str, ...] = (),
    label: str,
) -> None:
    unknown = sorted(set(raw) - set(allowed))
    if unknown:
        raise LedgerError(f"{label} has unsupported field(s): {', '.join(unknown)}.")
    missing = [field for field in required if field not in raw]
    if missing:
        raise LedgerError(f"{label} is missing required field(s): {', '.join(missing)}.")


def enum_value(value: Any, allowed: tuple[str, ...], field: str) -> str:
    if not isinstance(value, str) or value not in allowed:
        raise LedgerError(f"{field} must be one of: {', '.join(allowed)}.")
    return value


def slug(value: Any, field: str, *, task: bool = False, metric: bool = False) -> str:
    if not isinstance(value, str):
        raise LedgerError(f"{field} must be a string.")
    pattern = _TASK_RE if task else _METRIC_RE if metric else _SLUG_RE
    if not pattern.fullmatch(value):
        raise LedgerError(f"{field} has an invalid identifier format.")
    return value


def text_value(
    value: Any,
    field: str,
    *,
    max_chars: int,
    required: bool = False,
    default: str | None = None,
) -> str | None:
    if value is None:
        if required:
            raise LedgerError(f"{field} is required and must be a non-empty string.")
        return default
    if not isinstance(value, str):
        raise LedgerError(f"{field} must be a string.")
    if required and not value.strip():
        raise LedgerError(f"{field} must not be empty.")
    if len(value) > max_chars:
        raise LedgerPayloadTooLargeError(f"{field} exceeds {max_chars} characters.")
    if any(ord(ch) < 32 and ch not in "\n\t" for ch in value):
        raise LedgerError(f"{field} contains unsupported control characters.")
    return value


def strict_bool(value: Any, field: str, *, default: bool | None = None) -> bool:
    if value is None and default is not None:
        return default
    if not isinstance(value, bool):
        raise LedgerError(f"{field} must be a boolean.")
    return value


def bounded_int(value: Any, field: str, *, minimum: int, maximum: int, default: int | None = None) -> int:
    if value is None and default is not None:
        return default
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
        raise LedgerError(f"{field} must be an integer from {minimum} to {maximum}.")
    return value


def finite_number(
    value: Any,
    field: str,
    *,
    minimum: float | None = None,
    maximum: float = MAX_ABS_SCORE,
    default: float | None = None,
) -> float:
    if value is None and default is not None:
        return default
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise LedgerError(f"{field} must be a finite number.")
    converted = float(value)
    if not math.isfinite(converted) or converted < -maximum or converted > maximum:
        raise DomainInvariantError(f"{field} must be finite and within +/-{maximum:g}.")
    if minimum is not None and converted < minimum:
        raise DomainInvariantError(f"{field} must be at least {minimum:g}.")
    return converted


def optional_number(raw: Mapping[str, Any], field: str, *, minimum: float | None = None) -> float | None:
    if raw.get(field) is None:
        return None
    return finite_number(raw[field], field, minimum=minimum)


def sha256_hex(value: Any, field: str, *, required: bool = False) -> str | None:
    if value is None:
        if required:
            raise DomainInvariantError(f"{field} is required (lowercase 64-character SHA-256 hex).")
        return None
    if not isinstance(value, str) or not _SHA256_RE.fullmatch(value):
        raise LedgerError(f"{field} must be a 64-character lowercase SHA-256 hex digest.")
    return value


def uuid_value(value: Any, field: str) -> str:
    if not isinstance(value, str) or not _UUID_RE.fullmatch(value):
        raise LedgerError(f"{field} must be a canonical lowercase UUID.")
    return value


def idempotency_key(value: Any, field: str = "idempotencyKey") -> str:
    if not isinstance(value, str) or not _IDEMPOTENCY_RE.fullmatch(value):
        raise LedgerError(f"{field} must be 8-128 characters using letters, digits, '.', '_', ':', or '-'.")
    return value


def error_code(value: Any, field: str = "errorCode") -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not _CODE_RE.fullmatch(value):
        raise LedgerError(f"{field} has an invalid code format.")
    return value


def service_url(value: Any, field: str = "baseUrl") -> str:
    if not isinstance(value, str) or not value or len(value) > 300:
        raise LedgerError(f"{field} must be an http(s) URL of at most 300 characters.")
    if any(ch.isspace() or ord(ch) < 32 for ch in value):
        raise LedgerError(f"{field} must not contain whitespace or control characters.")
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError as exc:
        raise LedgerError(f"{field} is not a valid URL.") from exc
    host = (parsed.hostname or "").lower()
    if (
        parsed.scheme not in ("http", "https")
        or not host
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise LedgerError(f"{field} must be an http(s) origin/path without credentials, query, or fragment.")
    if parsed.scheme == "http" and host not in LOOPBACK_HOSTS:
        raise DomainInvariantError(f"{field} must use loopback for http or https for non-loopback hosts.")
    if port is not None and not 1 <= port <= 65535:
        raise LedgerError(f"{field} has an invalid port.")
    return value


def query_limit(value: Any) -> int:
    if value is None:
        return DEFAULT_LIMIT
    if isinstance(value, str) and value.isdigit():
        value = int(value)
    return bounded_int(value, "limit", minimum=1, maximum=MAX_LIMIT)


SERVER_INPUT_FIELDS = (
    "serverKey",
    "kind",
    "displayName",
    "baseUrl",
    "version",
    "status",
    "executionAllowed",
    "readinessDigest",
    "notes",
)
RUN_INPUT_FIELDS = (
    "idempotencyKey",
    "serverKey",
    "runKind",
    "taskName",
    "status",
    "httpStatus",
    "durationMs",
    "latencyBudgetMs",
    "runCount",
    "spreadMs",
    "limiter",
    "workVerified",
    "executionAllowed",
    "candidateCodeExecuted",
    "providerCallsMade",
    "quantumHardwareUsed",
    "errorCount",
    "errorCode",
    "detail",
)
SCORE_INPUT_FIELDS = (
    "idempotencyKey",
    "runId",
    "subjectKind",
    "subjectId",
    "taskName",
    "problemId",
    "metricName",
    "metricValue",
    "direction",
    "trustTier",
    "exactReference",
    "evaluations",
    "sampleCount",
    "spread",
    "limiter",
    "seed",
    "backend",
    "candidateSha256",
    "scorerSha256",
    "configSha256",
    "executionAllowed",
    "candidateCodeExecuted",
    "providerCallsMade",
    "quantumHardwareUsed",
    "evidence",
)
COUNCIL_INPUT_FIELDS = (
    "idempotencyKey",
    "runId",
    "taskName",
    "mode",
    "verdict",
    "taskSha256",
    "readinessExecutionAllowed",
    "consensusScore",
    "vetoedBy",
    "summary",
    "transcript",
)


def normalize_server(raw: Any, *, local_boundary: bool = True) -> dict[str, Any]:
    data = require_object(raw, "server")
    guard_payload(data, path="server")
    check_fields(data, allowed=SERVER_INPUT_FIELDS, required=("serverKey", "kind", "displayName", "baseUrl"), label="server")
    execution_allowed = strict_bool(data.get("executionAllowed"), "executionAllowed", default=False)
    status = enum_value(data.get("status", "unknown"), SERVER_STATUSES, "status")
    if local_boundary and execution_allowed:
        # Self-registration cannot certify candidate execution on the local workbench boundary.
        raise DomainInvariantError(
            "executionAllowed=true is not accepted from local server registration; mirror evaluation_readiness.py."
        )
    return {
        "serverKey": slug(data["serverKey"], "serverKey"),
        "kind": enum_value(data["kind"], SERVER_KINDS, "kind"),
        "displayName": text_value(data["displayName"], "displayName", max_chars=120, required=True),
        "baseUrl": service_url(data["baseUrl"]),
        "version": text_value(data.get("version"), "version", max_chars=40, default=None),
        "status": status,
        "executionAllowed": execution_allowed,
        "readinessDigest": sha256_hex(data.get("readinessDigest"), "readinessDigest"),
        "notes": text_value(data.get("notes"), "notes", max_chars=1000, default=None),
    }


def normalize_run(raw: Any, *, local_boundary: bool = True) -> dict[str, Any]:
    data = require_object(raw, "run")
    guard_payload(data, path="run")
    check_fields(
        data,
        allowed=RUN_INPUT_FIELDS,
        required=("idempotencyKey", "runKind", "status", "durationMs", "workVerified"),
        label="run",
    )
    duration_ms = bounded_int(data["durationMs"], "durationMs", minimum=0, maximum=MAX_DURATION_MS)
    budget = (
        None
        if data.get("latencyBudgetMs") is None
        else bounded_int(data["latencyBudgetMs"], "latencyBudgetMs", minimum=1, maximum=MAX_DURATION_MS)
    )
    status = enum_value(data["status"], RUN_STATUSES, "status")
    error_count = bounded_int(data.get("errorCount"), "errorCount", minimum=0, maximum=MAX_RUN_COUNT, default=0)
    if status == "ok" and error_count:
        raise DomainInvariantError("errorCount must be 0 when run status is 'ok'; use 'partial' or 'error' otherwise.")
    if status == "error" and not data.get("errorCode"):
        raise DomainInvariantError("errorCode is required when run status is 'error'.")
    code = error_code(data.get("errorCode"))
    execution_allowed = strict_bool(data.get("executionAllowed"), "executionAllowed", default=False)
    candidate_executed = strict_bool(data.get("candidateCodeExecuted"), "candidateCodeExecuted", default=False)
    work_verified = strict_bool(data["workVerified"], "workVerified")
    provider_calls = bounded_int(data.get("providerCallsMade"), "providerCallsMade", minimum=0, maximum=1_000_000, default=0)
    quantum_used = strict_bool(data.get("quantumHardwareUsed"), "quantumHardwareUsed", default=False)
    if quantum_used:
        raise DomainInvariantError("quantumHardwareUsed=true is unsupported: Studio has no QPU execution path.")
    if local_boundary and (candidate_executed or provider_calls or execution_allowed):
        raise DomainInvariantError(
            "The local workbench boundary records offline runs only: executionAllowed, candidateCodeExecuted, "
            "and providerCallsMade must be false/0."
        )
    if candidate_executed and not (execution_allowed and work_verified):
        raise DomainInvariantError("candidateCodeExecuted=true requires executionAllowed=true and workVerified=true.")
    if status == "ok" and not work_verified:
        raise DomainInvariantError("workVerified=true is required for an 'ok' run; unverified work is not a pass.")
    normalized = {
        "idempotencyKey": idempotency_key(data["idempotencyKey"]),
        "serverKey": None if data.get("serverKey") is None else slug(data["serverKey"], "serverKey"),
        "runKind": enum_value(data["runKind"], RUN_KINDS, "runKind"),
        "taskName": None if data.get("taskName") is None else slug(data["taskName"], "taskName", task=True),
        "status": status,
        "httpStatus": (
            None
            if data.get("httpStatus") is None
            else bounded_int(data["httpStatus"], "httpStatus", minimum=100, maximum=599)
        ),
        "durationMs": duration_ms,
        "latencyBudgetMs": budget,
        "withinBudget": None if budget is None else duration_ms <= budget,
        "runCount": bounded_int(data.get("runCount"), "runCount", minimum=1, maximum=MAX_RUN_COUNT, default=1),
        "spreadMs": optional_number(data, "spreadMs", minimum=0.0),
        "limiter": text_value(data.get("limiter"), "limiter", max_chars=500, default=None),
        "workVerified": work_verified,
        "executionAllowed": execution_allowed,
        "candidateCodeExecuted": candidate_executed,
        "providerCallsMade": provider_calls,
        "quantumHardwareUsed": False,
        "errorCount": error_count,
        "errorCode": code,
        "detail": text_value(data.get("detail"), "detail", max_chars=1000, default=None),
    }
    normalized["recordDigest"] = object_sha256(normalized)
    return normalized


def normalize_score(raw: Any, *, local_boundary: bool = True) -> dict[str, Any]:
    data = require_object(raw, "modelScore")
    guard_payload(data, path="modelScore")
    check_fields(
        data,
        allowed=SCORE_INPUT_FIELDS,
        required=(
            "idempotencyKey",
            "subjectKind",
            "subjectId",
            "taskName",
            "metricName",
            "metricValue",
            "direction",
            "trustTier",
            "backend",
            "configSha256",
            "evidence",
        ),
        label="modelScore",
    )
    tier = enum_value(data["trustTier"], TRUST_TIERS, "trustTier")
    rules = TRUST_TIER_RULES[tier]
    direction = enum_value(data["direction"], DIRECTIONS, "direction")
    value = finite_number(data["metricValue"], "metricValue")
    reference = optional_number(data, "exactReference")
    gap = None
    if reference is not None:
        gap = (reference - value) if direction == "maximize" else (value - reference)
    subject_kind = enum_value(data["subjectKind"], SUBJECT_KINDS, "subjectKind")
    candidate_hash = sha256_hex(data.get("candidateSha256"), "candidateSha256")
    scorer_hash = sha256_hex(
        data.get("scorerSha256"),
        "scorerSha256",
        required=bool(rules["requiresScorerHash"]),
    )
    if subject_kind == "candidate" and candidate_hash is None:
        raise DomainInvariantError("candidateSha256 is required when subjectKind is 'candidate'.")
    execution_allowed = strict_bool(data.get("executionAllowed"), "executionAllowed", default=False)
    candidate_executed = strict_bool(data.get("candidateCodeExecuted"), "candidateCodeExecuted", default=False)
    provider_calls = strict_bool(data.get("providerCallsMade"), "providerCallsMade", default=False)
    quantum_used = strict_bool(data.get("quantumHardwareUsed"), "quantumHardwareUsed", default=False)
    if quantum_used:
        raise DomainInvariantError("quantumHardwareUsed=true is unsupported: Studio has no QPU execution path.")
    if candidate_executed and not rules["allowsCandidateExecution"]:
        raise DomainInvariantError(f"trustTier '{tier}' cannot record executed candidate code.")
    if candidate_executed and not execution_allowed:
        raise DomainInvariantError("candidateCodeExecuted=true requires executionAllowed=true.")
    if local_boundary and (candidate_executed or provider_calls or execution_allowed or tier == "trusted_rescore"):
        raise DomainInvariantError(
            "The local workbench boundary accepts offline diagnostic/exact records only; "
            "trusted candidate rescores belong to an approved trusted-scorer boundary."
        )
    run_id = None if data.get("runId") is None else uuid_value(data["runId"], "runId")
    normalized = {
        "idempotencyKey": idempotency_key(data["idempotencyKey"]),
        "runId": run_id,
        "subjectKind": subject_kind,
        "subjectId": slug(data["subjectId"], "subjectId"),
        "taskName": slug(data["taskName"], "taskName", task=True),
        "problemId": None if data.get("problemId") is None else slug(data["problemId"], "problemId"),
        "metricName": slug(data["metricName"], "metricName", metric=True),
        "metricValue": value,
        "direction": direction,
        "trustTier": tier,
        "exactReference": reference,
        "optimalityGap": gap,
        "evaluations": (
            None
            if data.get("evaluations") is None
            else bounded_int(data["evaluations"], "evaluations", minimum=0, maximum=MAX_EVALUATIONS)
        ),
        "sampleCount": bounded_int(data.get("sampleCount"), "sampleCount", minimum=1, maximum=MAX_EVALUATIONS, default=1),
        "spread": optional_number(data, "spread", minimum=0.0),
        "limiter": text_value(data.get("limiter"), "limiter", max_chars=500, default=None),
        "seed": (
            None
            if data.get("seed") is None
            else bounded_int(data["seed"], "seed", minimum=-(2**63), maximum=2**63 - 1)
        ),
        "backend": text_value(data["backend"], "backend", max_chars=80, required=True),
        "candidateSha256": candidate_hash,
        "scorerSha256": scorer_hash,
        "configSha256": sha256_hex(data["configSha256"], "configSha256", required=True),
        "executionAllowed": execution_allowed,
        "candidateCodeExecuted": candidate_executed,
        "providerCallsMade": provider_calls,
        "quantumHardwareUsed": False,
        "evidence": text_value(data["evidence"], "evidence", max_chars=1000, required=True),
    }
    normalized["recordDigest"] = object_sha256(normalized)
    return normalized


def normalize_council_session(raw: Any, *, local_boundary: bool = True) -> dict[str, Any]:
    data = require_object(raw, "councilSession")
    guard_payload(data, path="councilSession")
    check_fields(
        data,
        allowed=COUNCIL_INPUT_FIELDS,
        required=(
            "idempotencyKey",
            "mode",
            "verdict",
            "taskSha256",
            "readinessExecutionAllowed",
            "consensusScore",
            "vetoedBy",
            "summary",
            "transcript",
        ),
        label="councilSession",
    )
    transcript = data["transcript"]
    if not isinstance(transcript, Mapping):
        raise LedgerError("transcript must be a JSON object.")
    transcript_json = canonical_json(transcript)
    if len(transcript_json.encode("utf-8")) > MAX_TRANSCRIPT_BYTES:
        raise LedgerPayloadTooLargeError("transcript exceeds the council transcript size limit.")
    vetoed_by = data["vetoedBy"]
    if not isinstance(vetoed_by, list) or any(seat not in SEAT_IDS for seat in vetoed_by):
        raise LedgerError(f"vetoedBy must be a list of seat ids: {', '.join(SEAT_IDS)}.")
    if len(set(vetoed_by)) != len(vetoed_by):
        raise LedgerError("vetoedBy must not contain duplicate seat ids.")
    verdict = enum_value(data["verdict"], COUNCIL_VERDICTS, "verdict")
    if vetoed_by and verdict == "approve_local":
        raise DomainInvariantError("verdict 'approve_local' is inconsistent with an active seat veto.")
    readiness_allowed = strict_bool(data["readinessExecutionAllowed"], "readinessExecutionAllowed")
    if local_boundary and readiness_allowed:
        raise DomainInvariantError("readinessExecutionAllowed must mirror local fail-closed readiness (false).")
    run_id = None if data.get("runId") is None else uuid_value(data["runId"], "runId")
    normalized = {
        "idempotencyKey": idempotency_key(data["idempotencyKey"]),
        "runId": run_id,
        "taskName": None if data.get("taskName") is None else slug(data["taskName"], "taskName", task=True),
        "mode": enum_value(data["mode"], COUNCIL_MODES, "mode"),
        "verdict": verdict,
        "taskSha256": sha256_hex(data["taskSha256"], "taskSha256", required=True),
        "readinessExecutionAllowed": readiness_allowed,
        "consensusScore": finite_number(data["consensusScore"], "consensusScore", minimum=0.0, maximum=1.0),
        "vetoedBy": sorted(set(vetoed_by)),
        "summary": text_value(data["summary"], "summary", max_chars=2000, required=True),
        "transcript": dict(transcript),
    }
    normalized["recordDigest"] = object_sha256(normalized)
    return normalized
