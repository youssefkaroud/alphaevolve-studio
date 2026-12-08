#!/usr/bin/env python3
"""Stdin/stdout JSON bridge behind LocalStudioServer's thin REST transport.

Reads one envelope ``{op, query, path, body, idempotencyKey}`` from stdin and
writes ``{status, body}`` as JSON. All validation, idempotency, trust-tier
quarantine, and readiness re-checks live in studio_ledger / studio_council.
No provider credentials are read, accepted, or echoed, and no candidate code or
model provider is ever invoked from this boundary.
"""

from __future__ import annotations

import json
from pathlib import Path
import sys
import time
from typing import Any, Callable, Mapping

import evaluation_readiness
import studio_aspects
from studio_codec import (
    KIND_PROMPT,
    KIND_TRANSCRIPT,
    CodecError,
    decode_payload,
    encode_payload,
    format_from_media_type,
)
from studio import _compute_solve_bundle, _load_yaml, _record_solve_result
from studio_council import build_prompt_pack, build_task_context, run_offline_council, validate_transcript
from studio_council.context import INTENTS, build_architecture_context
from studio_ledger import (
    COUNCIL_MODES,
    COUNCIL_VERDICTS,
    DIRECTIONS,
    RUN_KINDS,
    RUN_STATUSES,
    SERVER_KINDS,
    SERVER_STATUSES,
    SUBJECT_KINDS,
    TRUST_TIERS,
    LedgerError,
    LedgerNotFoundError,
    LedgerStore,
    UnsupportedMediaTypeError,
    resolve_ledger_path,
)
from studio_ledger.domain import (
    guard_payload,
    idempotency_key as validate_idempotency_key,
    query_limit,
    require_object,
    slug,
    strict_bool,
    text_value,
)

ROOT = Path(__file__).resolve().parent
MAX_ENVELOPE_BYTES = 1_600_000


def _query(envelope: Mapping[str, Any], allowed: tuple[str, ...]) -> dict[str, str]:
    raw = envelope.get("query") or {}
    data = require_object(raw, "query")
    unknown = sorted(set(data) - set(allowed))
    if unknown:
        raise LedgerError(f"Unsupported query parameter(s): {', '.join(unknown)}.")
    for key, value in data.items():
        if not isinstance(value, str) or len(value) > 200:
            raise LedgerError(f"Query parameter '{key}' must be a short string.")
    return dict(data)


def _path_params(envelope: Mapping[str, Any]) -> dict[str, Any]:
    return dict(require_object(envelope.get("path") or {}, "path"))


def _body_object(envelope: Mapping[str, Any], label: str = "request") -> dict[str, Any]:
    return dict(require_object(envelope.get("body"), label))


def _optional_enum(query: Mapping[str, str], name: str, allowed: tuple[str, ...]) -> str | None:
    value = query.get(name)
    if value is None:
        return None
    if value not in allowed:
        raise LedgerError(f"{name} must be one of: {', '.join(allowed)}.")
    return value


def _merge_idempotency_key(body: dict[str, Any], header_key: str | None, *, label: str) -> str | None:
    if header_key is not None:
        header_key = validate_idempotency_key(header_key, "Idempotency-Key")
    body_key = body.get("idempotencyKey")
    if body_key is not None:
        body_key = validate_idempotency_key(body_key, f"{label}.idempotencyKey")
    if header_key and body_key and header_key != body_key:
        raise LedgerError("Idempotency-Key header must match idempotencyKey when both are supplied.")
    return body_key or header_key


def _workspace_task(task_name: Any) -> tuple[str, Path]:
    name = slug(task_name, "taskName", task=True)
    tasks_root = (ROOT / "tasks").resolve()
    candidate = (tasks_root / name).resolve()
    if candidate.parent != tasks_root or not (candidate / "task.yaml").is_file():
        raise LedgerNotFoundError("Task was not found in the Studio tasks directory.")
    return name, candidate


def _council_context(body: Mapping[str, Any], *, allow_solve: bool) -> Any:
    intent = body.get("intent")
    if intent is not None and intent not in INTENTS:
        raise LedgerError(f"intent must be one of: {', '.join(INTENTS)}.")
    question = text_value(body.get("question"), "question", max_chars=2000)
    task_name = body.get("taskName")
    want_solve = strict_bool(body.get("solve"), "solve", default=False) if allow_solve else False
    if task_name is not None:
        name, task_path = _workspace_task(task_name)
        summary = None
        if want_solve:
            result, _, _ = _compute_solve_bundle(str(task_path))
            summary = result["solution"]
        resolved_intent = intent or ("local_solve" if want_solve else "task_review")
        return build_task_context(
            task_path,
            intent=resolved_intent,
            question=question,
            solver_summary=summary,
            repo=ROOT,
        )
    if want_solve:
        raise LedgerError("solve=true requires taskName.")
    resolved_intent = intent or "architecture_review"
    if resolved_intent not in ("architecture_review", "task_review"):
        raise LedgerError(f"intent '{resolved_intent}' requires taskName.")
    goal = question or (
        "Review AlphaEvolve Studio architecture: separate necessary components from unnecessary ones, "
        "preserve fail-closed execution and provenance-bound scores, and keep default local startup minimal."
    )
    return build_architecture_context(goal=goal, question=question)


# -- Operation handlers --------------------------------------------------


def op_ledger_stats(envelope: Mapping[str, Any], store: LedgerStore) -> tuple[int, Any]:
    _query(envelope, ())
    return 200, store.stats()


def op_servers_list(envelope: Mapping[str, Any], store: LedgerStore) -> tuple[int, Any]:
    _query(envelope, ())
    return 200, store.list_servers()


def op_servers_upsert(envelope: Mapping[str, Any], store: LedgerStore) -> tuple[int, Any]:
    _query(envelope, ())
    body = store.register_server(_body_object(envelope, "server"))
    return (201 if body.get("created") else 200), body


def op_servers_get(envelope: Mapping[str, Any], store: LedgerStore) -> tuple[int, Any]:
    _query(envelope, ())
    key = _path_params(envelope).get("serverKey")
    return 200, store.get_server(key)


def op_runs_list(envelope: Mapping[str, Any], store: LedgerStore) -> tuple[int, Any]:
    query = _query(envelope, ("limit", "serverKey", "runKind", "taskName", "status"))
    return 200, store.list_runs(
        limit=query.get("limit"),
        server_key=query.get("serverKey"),
        run_kind=_optional_enum(query, "runKind", RUN_KINDS),
        task_name=query.get("taskName"),
        status=_optional_enum(query, "status", RUN_STATUSES),
    )


def op_runs_create(envelope: Mapping[str, Any], store: LedgerStore) -> tuple[int, Any]:
    _query(envelope, ())
    body = _body_object(envelope, "run")
    key = _merge_idempotency_key(body, envelope.get("idempotencyKey"), label="run")
    if key is not None:
        body["idempotencyKey"] = key
    recorded = store.record_run(body)
    return (200 if recorded["idempotentReplay"] else 201), recorded


def op_scores_list(envelope: Mapping[str, Any], store: LedgerStore) -> tuple[int, Any]:
    query = _query(envelope, ("limit", "taskName", "metricName", "trustTier", "subjectId"))
    return 200, store.list_scores(
        limit=query.get("limit"),
        task_name=query.get("taskName"),
        metric_name=query.get("metricName"),
        trust_tier=_optional_enum(query, "trustTier", TRUST_TIERS),
        subject_id=query.get("subjectId"),
    )


def op_scores_create(envelope: Mapping[str, Any], store: LedgerStore) -> tuple[int, Any]:
    _query(envelope, ())
    body = _body_object(envelope, "modelScore")
    key = _merge_idempotency_key(body, envelope.get("idempotencyKey"), label="modelScore")
    if key is not None:
        body["idempotencyKey"] = key
    recorded = store.record_score(body)
    return (200 if recorded["idempotentReplay"] else 201), recorded


def op_scores_rankings(envelope: Mapping[str, Any], store: LedgerStore) -> tuple[int, Any]:
    query = _query(envelope, ("taskName", "metricName", "trustTier", "limit"))
    if not query.get("taskName"):
        raise LedgerError("taskName query parameter is required.")
    return 200, store.rank_scores(
        task_name=query["taskName"],
        metric_name=query.get("metricName") or "objective",
        trust_tier=_optional_enum(query, "trustTier", TRUST_TIERS),
        limit=query.get("limit"),
    )


def op_scores_summary(envelope: Mapping[str, Any], store: LedgerStore) -> tuple[int, Any]:
    query = _query(envelope, ("taskName",))
    return 200, store.score_summary(task_name=query.get("taskName"))


def op_health_summary(envelope: Mapping[str, Any], store: LedgerStore) -> tuple[int, Any]:
    query = _query(envelope, ("serverKey",))
    return 200, store.health_summary(server_key=query.get("serverKey"))


def op_solves_create(envelope: Mapping[str, Any], store: LedgerStore) -> tuple[int, Any]:
    _query(envelope, ())
    body = _body_object(envelope, "solveRequest")
    guard_payload(body, path="solveRequest")
    unknown = sorted(set(body) - {"taskName", "record", "idempotencyKey"})
    if unknown:
        raise LedgerError(f"solveRequest has unsupported field(s): {', '.join(unknown)}.")
    name, task_path = _workspace_task(body.get("taskName"))
    record = strict_bool(body.get("record"), "record", default=True)
    retry_key = _merge_idempotency_key(body, envelope.get("idempotencyKey"), label="solveRequest")
    try:
        result, config, duration_ms = _compute_solve_bundle(str(task_path))
    except ValueError as exc:
        raise LedgerError(str(exc)) from exc
    readiness = evaluation_readiness.current_readiness(ROOT)
    receipt = None
    if record:
        receipt = store.record_solve_bundle(
            task_name=name,
            task_config=config,
            solve_result=result,
            duration_ms=duration_ms,
            idempotency_prefix=retry_key,
            execution_allowed=bool(readiness.get("executionAllowed")),
            readiness=readiness,
        )
    status = 200 if (receipt is None or receipt["run"]["idempotentReplay"]) else 201
    return status, {
        "taskName": name,
        "solve": result,
        "ledger": receipt,
        "executionAllowed": bool(readiness.get("executionAllowed")),
        "candidateCodeExecuted": False,
        "providerCallsMade": False,
        "quantumHardwareUsed": False,
    }


_WIRE_FORMATS = ("json", "toon", "xml")


def _wire_format(value: Any) -> str:
    if value is None:
        return "json"
    if not isinstance(value, str) or value not in _WIRE_FORMATS:
        raise LedgerError("format must be one of json, toon, or xml.")
    return value


def _wire_views(payload: Mapping[str, Any], fmt: str, kind: str) -> dict[str, Any]:
    """Alternate encodings of one validated object; JSON stays canonical."""
    views: dict[str, Any] = {"format": fmt, "jsonBasis": "canonical"}
    try:
        views[fmt] = encode_payload(fmt, payload, kind=kind)
    except CodecError as exc:
        raise LedgerError(str(exc)) from exc
    return views


@studio_aspects.weave(
    point_id="studio_api.council.deliberate",
    kind="operation",
    inspect_args=(1,),
)
def op_council_deliberate(envelope: Mapping[str, Any], store: LedgerStore) -> tuple[int, Any]:
    _query(envelope, ())
    body = _body_object(envelope, "councilRequest")
    guard_payload(body, path="councilRequest")
    unknown = sorted(set(body) - {"taskName", "intent", "question", "solve", "record", "format"})
    if unknown:
        raise LedgerError(f"councilRequest has unsupported field(s): {', '.join(unknown)}.")
    view = _wire_format(body.get("format"))
    started = time.perf_counter()
    context = _council_context(body, allow_solve=True)
    transcript = run_offline_council(context)
    duration_ms = max(0, round((time.perf_counter() - started) * 1000))
    record = strict_bool(body.get("record"), "record", default=False)
    receipt = None
    if record:
        receipt = store.record_council_bundle(transcript=transcript, duration_ms=duration_ms)
    return 200, {
        "transcript": transcript,
        "ledger": receipt,
        "consensusIsAdvisory": True,
        "executionAllowed": transcript["safety"]["executionAllowed"],
        "candidateCodeExecuted": False,
        "providerCallsMade": False,
        "quantumHardwareUsed": False,
        "wireFormats": ["json", "toon", "xml"],
        "views": _wire_views(transcript, view, KIND_TRANSCRIPT),
    }


@studio_aspects.weave(point_id="studio_api.council.promptPack", kind="operation")
def op_council_prompt_pack(envelope: Mapping[str, Any], store: LedgerStore) -> tuple[int, Any]:
    _query(envelope, ())
    body = _body_object(envelope, "promptPackRequest") if envelope.get("body") is not None else {}
    guard_payload(body, path="promptPackRequest")
    unknown = sorted(set(body) - {"taskName", "intent", "question", "format"})
    if unknown:
        raise LedgerError(f"promptPackRequest has unsupported field(s): {', '.join(unknown)}.")
    if body.get("taskName") is not None and body.get("intent") is None:
        body = {**body, "intent": "prompt_pack"}
    view = _wire_format(body.get("format"))
    context = _council_context(body, allow_solve=False)
    pack = build_prompt_pack(context)
    if view != "json":
        return 200, {"format": pack["format"], "views": _wire_views(pack, view, KIND_PROMPT)}
    return 200, pack


@studio_aspects.weave(
    point_id="studio_api.council.ingest",
    kind="operation",
    inspect_args=(1,),
)
def op_council_ingest(envelope: Mapping[str, Any], store: LedgerStore) -> tuple[int, Any]:
    _query(envelope, ())
    raw = _decode_transcript_envelope(envelope)
    retry_key = validate_idempotency_key(envelope["idempotencyKey"], "Idempotency-Key") if envelope.get("idempotencyKey") else None
    readiness = evaluation_readiness.current_readiness(ROOT)
    task_info = raw.get("task")
    task_name = task_info.get("name") if isinstance(task_info, Mapping) else None
    evidence_packet = None
    expected_sha = None
    if task_name is not None:
        _, task_path = _workspace_task(task_name)
        framed = build_task_context(task_path, repo=ROOT)
        evidence_packet = framed.evidence
        expected_sha = framed.task_sha256
    started = time.perf_counter()
    validated = validate_transcript(
        raw,
        readiness=readiness,
        evidence_packet=evidence_packet,
        expected_task_sha256=expected_sha,
    )
    duration_ms = max(0, round((time.perf_counter() - started) * 1000))
    receipt = store.record_council_bundle(
        transcript=validated,
        duration_ms=duration_ms,
        idempotency_prefix=retry_key,
    )
    status = 200 if receipt["session"]["idempotentReplay"] else 201
    return status, {
        "accepted": True,
        "session": receipt["session"],
        "run": receipt["run"],
        "consensusIsAdvisory": True,
        "executionAllowed": receipt["session"]["readinessExecutionAllowed"],
        "candidateCodeExecuted": False,
        "providerCallsMade": False,
        "quantumHardwareUsed": False,
        "note": "Stored as an advisory transcript; readiness gates and score trust tiers were not modified.",
    }


def _decode_transcript_envelope(envelope: Mapping[str, Any]) -> dict[str, Any]:
    """Accept a JSON body or a {text, format} body carrying TOON or XML text."""
    body = _body_object(envelope, "transcript")
    fmt = _wire_format(body.get("format"))
    if fmt == "json":
        if "transcript" in body:
            value = body["transcript"]
        elif "text" not in body and body.get("format") == "json":
            value = body
        else:
            # The REST route posts the transcript object directly (no wrapper).
            value = {key: item for key, item in body.items() if key != "format"}
        if not isinstance(value, Mapping):
            raise LedgerError("transcript must be a JSON object.")
        return dict(value)
    text = body.get("text")
    if not isinstance(text, str) or not text.strip():
        raise LedgerError("Alternate transcript formats require a non-empty 'text' payload.")
    if set(body) - {"format", "text", "taskName"}:
        raise LedgerError("Alternate transcript payloads accept only format, text, and taskName.")
    try:
        decoded = decode_payload(fmt, text, kind=KIND_TRANSCRIPT, max_bytes=240_000)
    except CodecError as exc:
        raise UnsupportedMediaTypeError(
            f"Body could not be decoded as {fmt.upper()}: {exc}"
        ) from exc
    if not isinstance(decoded, Mapping):
        raise UnsupportedMediaTypeError("Decoded transcript must be an object.")
    return dict(decoded)


def op_council_list(envelope: Mapping[str, Any], store: LedgerStore) -> tuple[int, Any]:
    query = _query(envelope, ("taskName", "limit"))
    # List responses stay metadata-only; fetch /council/sessions/{id} for a transcript.
    return 200, store.list_council_sessions(
        limit=query.get("limit"),
        task_name=query.get("taskName"),
        include_transcripts=False,
    )


def op_council_get(envelope: Mapping[str, Any], store: LedgerStore) -> tuple[int, Any]:
    _query(envelope, ())
    session_id = _path_params(envelope).get("sessionId")
    return 200, store.get_council_session(session_id)


OPERATIONS: dict[str, Callable[[Mapping[str, Any], LedgerStore], tuple[int, Any]]] = {
    "ledger.stats": op_ledger_stats,
    "servers.list": op_servers_list,
    "servers.upsert": op_servers_upsert,
    "servers.get": op_servers_get,
    "runs.list": op_runs_list,
    "runs.create": op_runs_create,
    "scores.list": op_scores_list,
    "scores.create": op_scores_create,
    "scores.rankings": op_scores_rankings,
    "scores.summary": op_scores_summary,
    "health.summary": op_health_summary,
    "solves.create": op_solves_create,
    "council.deliberate": op_council_deliberate,
    "aspects.describe": lambda envelope, store: (200, _aspect_seams()),  # store unused
    "council.promptPack": op_council_prompt_pack,
    "council.ingest": op_council_ingest,
    "council.list": op_council_list,
    "council.get": op_council_get,
}


def handle_envelope(raw: Any, *, store: LedgerStore | None = None) -> tuple[int, Any]:
    try:
        envelope = require_object(raw, "envelope")
        op = envelope.get("op")
        handler = OPERATIONS.get(op) if isinstance(op, str) else None
        if handler is None:
            raise LedgerError("Unsupported bridge operation.")
        if op == "aspects.describe":
            # Pure metadata: no ledger connection is opened or created.
            return handler(envelope, store)  # type: ignore[arg-type]
        owned = store is None
        active = store if store is not None else LedgerStore(resolve_ledger_path(ROOT))
        try:
            return handler(envelope, active)
        finally:
            if owned:
                active.close()
    except studio_aspects.AspectBoundaryError as exc:
        return exc.status, {"error": str(exc), "code": exc.code}
    except LedgerError as exc:
        return exc.status, {"error": str(exc), "code": exc.code}


def _aspect_seams() -> dict[str, Any]:
    """Describe the cross-cutting advice applied at this boundary (no payload values)."""
    return {
        "model": "before/around/after join points woven per operation",
        "aspects": studio_aspects.default_weaver().describe(),
        "note": "Advice rejects credential-like input, bounds depth/size, records monotonic durationMs and "
        "canonical SHA-256 provenance, and never opens a readiness gate.",
        "wireFormats": ["json", "toon", "xml"],
        "codecs": {
            "json": "canonical default (digests, SQLite, REST)",
            "toon": "TOON v4.4 text/toon view",
            "xml": "data-framed application/xml backbone",
        },
    }


def _decode_cli(format_name: str) -> int:
    """Decode one TOON/XML body from stdin to JSON for the Java facade.

    Used only by LocalStudioServer so the stdlib Java layer does not need a
    second codec implementation; the same bounded decoder validates the payload.
    """
    raw = sys.stdin.buffer.read(MAX_ENVELOPE_BYTES + 1)
    if len(raw) > MAX_ENVELOPE_BYTES:
        sys.stderr.write("payload_too_large\n")
        return 2
    try:
        decoded = decode_payload(format_name, raw, kind="generic", max_bytes=MAX_ENVELOPE_BYTES)
    except CodecError as exc:
        sys.stderr.write(f"invalid_payload: {exc}\n")
        return 2
    if not isinstance(decoded, dict):
        sys.stderr.write("invalid_payload: decoded payload must be an object\n")
        return 2
    sys.stdout.write(json.dumps(decoded, ensure_ascii=False, allow_nan=False))
    return 0


def main(argv: list[str] | None = None) -> int:
    arguments = sys.argv[1:] if argv is None else argv
    if arguments[:1] == ["--decode-payload"]:
        if len(arguments) != 2 or arguments[1] not in ("toon", "xml"):
            sys.stderr.write("usage: studio_api.py --decode-payload toon|xml\n")
            return 2
        return _decode_cli(arguments[1])
    raw = sys.stdin.buffer.read(MAX_ENVELOPE_BYTES + 1)
    if len(raw) > MAX_ENVELOPE_BYTES:
        status, body = 413, {"error": "Bridge envelope exceeds the local size limit.", "code": "payload_too_large"}
    else:
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            status, body = 400, {"error": "Bridge envelope must be valid UTF-8 JSON.", "code": "invalid_request"}
        else:
            try:
                status, body = handle_envelope(parsed)
            except Exception:  # never leak tracebacks or environment values over REST
                status, body = 500, {
                    "error": "Local Studio could not complete the request.",
                    "code": "internal_error",
                }
    sys.stdout.write(json.dumps({"status": status, "body": body}, ensure_ascii=False, allow_nan=False))
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
