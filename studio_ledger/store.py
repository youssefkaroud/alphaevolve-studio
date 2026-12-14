"""SQLite-backed storage for Studio's offline score, run-health, and council ledger.

Each write runs in a short ``BEGIN IMMEDIATE`` transaction under WAL so separate
local helper processes converge without sharing in-memory locks. Replaying an
idempotency key with an identical canonical digest returns the stored record
without side effects; reusing a key with different content fails with 409.
"""

from __future__ import annotations

import json
import os
import sqlite3
import uuid
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .domain import (
    DEFAULT_LIMIT,
    RUN_KINDS,
    RUN_STATUSES,
    SEAT_IDS,
    TRUST_TIER_RULES,
    TRUST_TIERS,
    DomainInvariantError,
    IdempotencyConflictError,
    LedgerError,
    LedgerNotFoundError,
    ReferenceNotFoundError,
    enum_value,
    normalize_council_session,
    normalize_run,
    normalize_score,
    normalize_server,
    object_sha256,
    query_limit,
    slug,
)

HERE = Path(__file__).resolve().parent
SCHEMA_PATH = HERE / "schema.sql"
DEFAULT_LEDGER_ENV = "STUDIO_LEDGER_DB"
RANKABLE_TIERS = tuple(tier for tier in TRUST_TIERS if TRUST_TIER_RULES[tier]["rankable"])


def utc_now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def resolve_ledger_path(root: Path, explicit: str | Path | None = None) -> Path | str:
    if explicit:
        candidate = str(explicit)
    else:
        configured = os.environ.get(DEFAULT_LEDGER_ENV, "").strip()
        candidate = configured or str(root / ".studio" / "ledger.sqlite3")
    if candidate == ":memory:":
        return ":memory:"
    return Path(candidate).expanduser().resolve()


def _bool_int(value: bool) -> int:
    return 1 if value else 0


def _row_bool(value: Any) -> bool:
    return bool(value)


class LedgerStore:
    """Small storage shell around pure domain normalizers."""

    def __init__(
        self,
        path: str | Path,
        *,
        local_boundary: bool = True,
        clock: Callable[[], str] = utc_now_iso,
        id_factory: Callable[[], str] = lambda: str(uuid.uuid4()),
    ) -> None:
        self.local_boundary = local_boundary
        self.clock = clock
        self.id_factory = id_factory
        self._memory_conn: sqlite3.Connection | None = None
        if str(path) == ":memory:":
            self.path: Path | str = ":memory:"
            self._memory_conn = self._open(":memory:")
            self._initialize(self._memory_conn)
        else:
            resolved = Path(path).expanduser().resolve()
            created_parent = not resolved.parent.exists()
            resolved.parent.mkdir(parents=True, exist_ok=True)
            if created_parent:
                try:
                    resolved.parent.chmod(0o700)
                except OSError:
                    pass
            existed = resolved.exists()
            self.path = resolved
            connection = self._open(str(resolved))
            try:
                self._initialize(connection)
            finally:
                connection.close()
            if not existed:
                try:
                    resolved.chmod(0o600)
                except OSError:
                    pass

    @staticmethod
    def _open(target: str) -> sqlite3.Connection:
        connection = sqlite3.connect(target, timeout=5.0, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 5000")
        return connection

    @staticmethod
    def _initialize(connection: sqlite3.Connection) -> None:
        connection.execute("PRAGMA journal_mode = WAL")
        connection.execute("PRAGMA synchronous = NORMAL")
        connection.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))

    @contextmanager
    def _connection(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        if self._memory_conn is not None:
            connection = self._memory_conn
            if write:
                connection.execute("BEGIN IMMEDIATE")
            try:
                yield connection
                if write:
                    connection.execute("COMMIT")
            except Exception:
                if write and connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise
            return
        connection = self._open(str(self.path))
        try:
            if write:
                connection.execute("BEGIN IMMEDIATE")
            yield connection
            if write:
                connection.execute("COMMIT")
        except Exception:
            if write and connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def close(self) -> None:
        if self._memory_conn is not None:
            self._memory_conn.close()
            self._memory_conn = None

    # -- Serialization -----------------------------------------------------

    @staticmethod
    def _server_json(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "serverKey": row["server_key"],
            "kind": row["kind"],
            "displayName": row["display_name"],
            "baseUrl": row["base_url"],
            "version": row["version"],
            "status": row["status"],
            "executionAllowed": _row_bool(row["execution_allowed"]),
            "readinessDigest": row["readiness_digest"],
            "notes": row["notes"],
            "createdAt": row["created_at"],
            "updatedAt": row["updated_at"],
            "lastSeenAt": row["last_seen_at"],
        }

    @staticmethod
    def _run_json(row: sqlite3.Row, *, replay: bool = False) -> dict[str, Any]:
        return {
            "id": row["id"],
            "idempotencyKey": row["idempotency_key"],
            "serverKey": row["server_key"],
            "runKind": row["run_kind"],
            "taskName": row["task_name"],
            "status": row["status"],
            "httpStatus": row["http_status"],
            "durationMs": row["duration_ms"],
            "latencyBudgetMs": row["latency_budget_ms"],
            "withinBudget": None if row["within_budget"] is None else _row_bool(row["within_budget"]),
            "runCount": row["run_count"],
            "spreadMs": row["spread_ms"],
            "limiter": row["limiter"],
            "workVerified": _row_bool(row["work_verified"]),
            "executionAllowed": _row_bool(row["execution_allowed"]),
            "candidateCodeExecuted": _row_bool(row["candidate_code_executed"]),
            "providerCallsMade": row["provider_calls_made"],
            "quantumHardwareUsed": _row_bool(row["quantum_hardware_used"]),
            "errorCount": row["error_count"],
            "errorCode": row["error_code"],
            "detail": row["detail"],
            "recordDigest": row["record_digest"],
            "createdAt": row["created_at"],
            "idempotentReplay": replay,
        }

    @staticmethod
    def _score_json(row: sqlite3.Row, *, replay: bool = False) -> dict[str, Any]:
        tier = row["trust_tier"]
        rules = TRUST_TIER_RULES[tier]
        return {
            "id": row["id"],
            "idempotencyKey": row["idempotency_key"],
            "runId": row["run_id"],
            "subjectKind": row["subject_kind"],
            "subjectId": row["subject_id"],
            "taskName": row["task_name"],
            "problemId": row["problem_id"],
            "metricName": row["metric_name"],
            "metricValue": row["metric_value"],
            "direction": row["direction"],
            "trustTier": tier,
            "verified": bool(rules["verified"]),
            "rankable": bool(rules["rankable"]),
            "exactReference": row["exact_reference"],
            "optimalityGap": row["optimality_gap"],
            "evaluations": row["evaluations"],
            "sampleCount": row["sample_count"],
            "spread": row["spread"],
            "limiter": row["limiter"],
            "seed": row["seed"],
            "backend": row["backend"],
            "candidateSha256": row["candidate_sha256"],
            "scorerSha256": row["scorer_sha256"],
            "configSha256": row["config_sha256"],
            "executionAllowed": _row_bool(row["execution_allowed"]),
            "candidateCodeExecuted": _row_bool(row["candidate_code_executed"]),
            "providerCallsMade": _row_bool(row["provider_calls_made"]),
            "quantumHardwareUsed": _row_bool(row["quantum_hardware_used"]),
            "evidence": row["evidence"],
            "recordDigest": row["record_digest"],
            "createdAt": row["created_at"],
            "idempotentReplay": replay,
        }

    @staticmethod
    def _council_json(row: sqlite3.Row, *, replay: bool = False, include_transcript: bool = True) -> dict[str, Any]:
        body = {
            "id": row["id"],
            "idempotencyKey": row["idempotency_key"],
            "runId": row["run_id"],
            "taskName": row["task_name"],
            "mode": row["mode"],
            "verdict": row["verdict"],
            "taskSha256": row["task_sha256"],
            "readinessExecutionAllowed": _row_bool(row["readiness_execution_allowed"]),
            "consensusScore": row["consensus_score"],
            "consensusIsAdvisory": True,
            "vetoedBy": json.loads(row["vetoed_by_json"]),
            "summary": row["summary"],
            "recordDigest": row["record_digest"],
            "createdAt": row["created_at"],
            "idempotentReplay": replay,
        }
        if include_transcript:
            body["transcript"] = json.loads(row["transcript_json"])
        return body

    RUN_SELECT = (
        "SELECT r.*, s.server_key AS server_key FROM service_runs r LEFT JOIN server_instances s ON s.id = r.server_id"
    )

    # -- Idempotency helper ------------------------------------------------

    @staticmethod
    def _check_replay(
        connection: sqlite3.Connection,
        table: str,
        key: str,
        digest: str,
    ) -> sqlite3.Row | None:
        if table not in {"service_runs", "model_scores", "council_sessions"}:
            raise RuntimeError("unsupported idempotent table")
        row = connection.execute(f"SELECT record_digest FROM {table} WHERE idempotency_key = ?", (key,)).fetchone()
        if row is None:
            return None
        if row["record_digest"] != digest:
            raise IdempotencyConflictError("idempotencyKey was already used with different content; choose a new key.")
        if table == "service_runs":
            return connection.execute(LedgerStore.RUN_SELECT + " WHERE r.idempotency_key = ?", (key,)).fetchone()
        return connection.execute(f"SELECT * FROM {table} WHERE idempotency_key = ?", (key,)).fetchone()

    # -- Server instances --------------------------------------------------

    def register_server(self, raw: Mapping[str, Any]) -> dict[str, Any]:
        data = normalize_server(raw, local_boundary=self.local_boundary)
        now = self.clock()
        with self._connection(write=True) as connection:
            existing = connection.execute(
                "SELECT * FROM server_instances WHERE server_key = ?", (data["serverKey"],)
            ).fetchone()
            created = existing is None
            server_id = self.id_factory() if created else existing["id"]
            created_at = now if created else existing["created_at"]
            connection.execute(
                """
                INSERT INTO server_instances (
                    id, server_key, kind, display_name, base_url, version, status,
                    execution_allowed, readiness_digest, notes, created_at, updated_at, last_seen_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(server_key) DO UPDATE SET
                    kind = excluded.kind,
                    display_name = excluded.display_name,
                    base_url = excluded.base_url,
                    version = excluded.version,
                    status = excluded.status,
                    execution_allowed = excluded.execution_allowed,
                    readiness_digest = excluded.readiness_digest,
                    notes = excluded.notes,
                    updated_at = excluded.updated_at,
                    last_seen_at = excluded.last_seen_at
                """,
                (
                    server_id,
                    data["serverKey"],
                    data["kind"],
                    data["displayName"],
                    data["baseUrl"],
                    data["version"],
                    data["status"],
                    _bool_int(data["executionAllowed"]),
                    data["readinessDigest"],
                    data["notes"],
                    created_at,
                    now,
                    now,
                ),
            )
            row = connection.execute("SELECT * FROM server_instances WHERE id = ?", (server_id,)).fetchone()
            body = self._server_json(row)
            body["created"] = created
            return body

    def list_servers(self) -> list[dict[str, Any]]:
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT * FROM server_instances ORDER BY created_at ASC, server_key ASC"
            ).fetchall()
            return [self._server_json(row) for row in rows]

    def get_server(self, server_key: str | None) -> dict[str, Any]:
        key = slug(server_key, "serverKey")
        with self._connection() as connection:
            row = connection.execute("SELECT * FROM server_instances WHERE server_key = ?", (key,)).fetchone()
            if row is None:
                raise LedgerNotFoundError("Server instance was not found.")
            body = self._server_json(row)
            runs = connection.execute(
                self.RUN_SELECT + " WHERE s.server_key = ? ORDER BY r.created_at DESC LIMIT ?",
                (key, DEFAULT_LIMIT),
            ).fetchall()
            body["recentRuns"] = [self._run_json(item) for item in runs]
            body["health"] = self._health_for(connection, key)
            return body

    # -- Service runs ------------------------------------------------------

    @staticmethod
    def _server_id(connection: sqlite3.Connection, server_key: str | None) -> str | None:
        if server_key is None:
            return None
        row = connection.execute("SELECT id FROM server_instances WHERE server_key = ?", (server_key,)).fetchone()
        if row is None:
            raise ReferenceNotFoundError("Referenced serverKey is not registered.")
        return row["id"]

    @staticmethod
    def _require_run(connection: sqlite3.Connection, run_id: str | None) -> None:
        if run_id is None:
            return
        row = connection.execute("SELECT id FROM service_runs WHERE id = ?", (run_id,)).fetchone()
        if row is None:
            raise ReferenceNotFoundError("Referenced runId was not found.")

    def _insert_run(
        self,
        connection: sqlite3.Connection,
        data: Mapping[str, Any],
        *,
        touch_server: bool = True,
    ) -> dict[str, Any]:
        replay = self._check_replay(connection, "service_runs", data["idempotencyKey"], data["recordDigest"])
        if replay is not None:
            return self._run_json(replay, replay=True)
        server_id = self._server_id(connection, data["serverKey"])
        run_id = self.id_factory()
        now = self.clock()
        connection.execute(
            """
            INSERT INTO service_runs (
                id, idempotency_key, server_id, run_kind, task_name, status, http_status,
                duration_ms, latency_budget_ms, within_budget, run_count, spread_ms, limiter,
                work_verified, execution_allowed, candidate_code_executed, provider_calls_made,
                quantum_hardware_used, error_count, error_code, detail, record_digest, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run_id,
                data["idempotencyKey"],
                server_id,
                data["runKind"],
                data["taskName"],
                data["status"],
                data["httpStatus"],
                data["durationMs"],
                data["latencyBudgetMs"],
                None if data["withinBudget"] is None else _bool_int(data["withinBudget"]),
                data["runCount"],
                data["spreadMs"],
                data["limiter"],
                _bool_int(data["workVerified"]),
                _bool_int(data["executionAllowed"]),
                _bool_int(data["candidateCodeExecuted"]),
                data["providerCallsMade"],
                0,
                data["errorCount"],
                data["errorCode"],
                data["detail"],
                data["recordDigest"],
                now,
            ),
        )
        if server_id is not None and touch_server:
            connection.execute("UPDATE server_instances SET last_seen_at = ? WHERE id = ?", (now, server_id))
        row = connection.execute(self.RUN_SELECT + " WHERE r.id = ?", (run_id,)).fetchone()
        return self._run_json(row)

    def record_run(self, raw: Mapping[str, Any]) -> dict[str, Any]:
        data = normalize_run(raw, local_boundary=self.local_boundary)
        with self._connection(write=True) as connection:
            return self._insert_run(connection, data)

    def list_runs(
        self,
        *,
        limit: Any = None,
        server_key: str | None = None,
        run_kind: str | None = None,
        task_name: str | None = None,
        status: str | None = None,
    ) -> list[dict[str, Any]]:
        capped = query_limit(limit)
        clauses: list[str] = []
        params: list[Any] = []
        if server_key is not None:
            clauses.append("s.server_key = ?")
            params.append(slug(server_key, "serverKey"))
        if run_kind is not None:
            clauses.append("r.run_kind = ?")
            params.append(enum_value(run_kind, RUN_KINDS, "runKind"))
        if task_name is not None:
            clauses.append("r.task_name = ?")
            params.append(slug(task_name, "taskName", task=True))
        if status is not None:
            clauses.append("r.status = ?")
            params.append(enum_value(status, RUN_STATUSES, "status"))
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        params.append(capped)
        with self._connection() as connection:
            rows = connection.execute(
                self.RUN_SELECT + where + " ORDER BY r.created_at DESC, r.id DESC LIMIT ?", params
            ).fetchall()
            return [self._run_json(row) for row in rows]

    # -- Model / solver scores --------------------------------------------

    def _insert_score(self, connection: sqlite3.Connection, data: Mapping[str, Any]) -> dict[str, Any]:
        replay = self._check_replay(connection, "model_scores", data["idempotencyKey"], data["recordDigest"])
        if replay is not None:
            return self._score_json(replay, replay=True)
        self._require_run(connection, data["runId"])
        score_id = self.id_factory()
        now = self.clock()
        connection.execute(
            """
            INSERT INTO model_scores (
                id, idempotency_key, run_id, subject_kind, subject_id, task_name, problem_id,
                metric_name, metric_value, direction, trust_tier, exact_reference, optimality_gap,
                evaluations, sample_count, spread, limiter, seed, backend, candidate_sha256,
                scorer_sha256, config_sha256, execution_allowed, candidate_code_executed,
                provider_calls_made, quantum_hardware_used, evidence, record_digest, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                score_id,
                data["idempotencyKey"],
                data["runId"],
                data["subjectKind"],
                data["subjectId"],
                data["taskName"],
                data["problemId"],
                data["metricName"],
                data["metricValue"],
                data["direction"],
                data["trustTier"],
                data["exactReference"],
                data["optimalityGap"],
                data["evaluations"],
                data["sampleCount"],
                data["spread"],
                data["limiter"],
                data["seed"],
                data["backend"],
                data["candidateSha256"],
                data["scorerSha256"],
                data["configSha256"],
                _bool_int(data["executionAllowed"]),
                _bool_int(data["candidateCodeExecuted"]),
                _bool_int(data["providerCallsMade"]),
                0,
                data["evidence"],
                data["recordDigest"],
                now,
            ),
        )
        row = connection.execute("SELECT * FROM model_scores WHERE id = ?", (score_id,)).fetchone()
        return self._score_json(row)

    def record_score(self, raw: Mapping[str, Any]) -> dict[str, Any]:
        data = normalize_score(raw, local_boundary=self.local_boundary)
        with self._connection(write=True) as connection:
            return self._insert_score(connection, data)

    def list_scores(
        self,
        *,
        limit: Any = None,
        task_name: str | None = None,
        metric_name: str | None = None,
        trust_tier: str | None = None,
        subject_id: str | None = None,
    ) -> list[dict[str, Any]]:
        capped = query_limit(limit)
        clauses: list[str] = []
        params: list[Any] = []
        if task_name is not None:
            clauses.append("task_name = ?")
            params.append(slug(task_name, "taskName", task=True))
        if metric_name is not None:
            clauses.append("metric_name = ?")
            params.append(slug(metric_name, "metricName", metric=True))
        if trust_tier is not None:
            clauses.append("trust_tier = ?")
            params.append(enum_value(trust_tier, TRUST_TIERS, "trustTier"))
        if subject_id is not None:
            clauses.append("subject_id = ?")
            params.append(slug(subject_id, "subjectId"))
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        params.append(capped)
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT * FROM model_scores" + where + " ORDER BY created_at DESC, id DESC LIMIT ?",
                params,
            ).fetchall()
            return [self._score_json(row) for row in rows]

    def rank_scores(
        self,
        *,
        task_name: str,
        metric_name: str = "objective",
        trust_tier: str | None = None,
        limit: Any = None,
    ) -> dict[str, Any]:
        task = slug(task_name, "taskName", task=True)
        metric = slug(metric_name, "metricName", metric=True)
        tier_filter = None if trust_tier is None else enum_value(trust_tier, TRUST_TIERS, "trustTier")
        capped = query_limit(limit)
        with self._connection() as connection:
            clauses = ["task_name = ?", "metric_name = ?"]
            params: list[Any] = [task, metric]
            if tier_filter is not None:
                clauses.append("trust_tier = ?")
                params.append(tier_filter)
            where = " AND ".join(clauses)
            rows = connection.execute(
                f"SELECT * FROM model_scores WHERE {where} ORDER BY created_at ASC, id ASC",
                params,
            ).fetchall()

        groups: dict[str, list[dict[str, Any]]] = {}
        excluded: dict[str, int] = {}
        for row in rows:
            item = self._score_json(row)
            tier = item["trustTier"]
            if not item["rankable"]:
                excluded[tier] = excluded.get(tier, 0) + 1
                continue
            groups.setdefault(tier, []).append(item)

        rankings: list[dict[str, Any]] = []
        for tier in TRUST_TIERS:
            items = groups.get(tier)
            if not items:
                continue
            direction = items[0]["direction"]
            reverse = direction == "maximize"
            ordered = sorted(
                items,
                key=lambda entry: (
                    -entry["metricValue"] if reverse else entry["metricValue"],
                    entry["createdAt"],
                    entry["id"],
                ),
            )
            ranked_items = []
            for position, entry in enumerate(ordered[:capped], start=1):
                enriched = dict(entry)
                enriched["rank"] = position
                ranked_items.append(enriched)
            rankings.append(
                {
                    "taskName": task,
                    "metricName": metric,
                    "trustTier": tier,
                    "verified": bool(TRUST_TIER_RULES[tier]["verified"]),
                    "direction": direction,
                    "totalRecords": len(ordered),
                    "items": ranked_items,
                }
            )
        return {
            "taskName": task,
            "metricName": metric,
            "rankings": rankings,
            "excludedNonRankable": [
                {
                    "trustTier": tier,
                    "count": count,
                    "reason": TRUST_TIER_RULES[tier]["description"],
                }
                for tier, count in sorted(excluded.items())
            ],
            "policy": "Scores are ranked only within the same task, metric, and trust tier; advisory and untrusted claims are never promoted.",
        }

    def score_summary(self, *, task_name: str | None = None) -> dict[str, Any]:
        task = None if task_name is None else slug(task_name, "taskName", task=True)
        where = "" if task is None else " WHERE task_name = ?"
        params: tuple[Any, ...] = () if task is None else (task,)
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT trust_tier, subject_kind, COUNT(*) AS n FROM model_scores"
                + where
                + " GROUP BY trust_tier, subject_kind",
                params,
            ).fetchall()
        by_tier: dict[str, dict[str, Any]] = {
            tier: {
                "trustTier": tier,
                "verified": bool(TRUST_TIER_RULES[tier]["verified"]),
                "rankable": bool(TRUST_TIER_RULES[tier]["rankable"]),
                "count": 0,
                "bySubjectKind": {},
            }
            for tier in TRUST_TIERS
        }
        total = 0
        for row in rows:
            tier = by_tier[row["trust_tier"]]
            tier["count"] += row["n"]
            tier["bySubjectKind"][row["subject_kind"]] = row["n"]
            total += row["n"]
        return {
            "taskName": task,
            "totalScores": total,
            "byTrustTier": [by_tier[tier] for tier in TRUST_TIERS if by_tier[tier]["count"]],
        }

    # -- Health summaries --------------------------------------------------

    @staticmethod
    def _health_for(connection: sqlite3.Connection, server_key: str | None) -> dict[str, Any]:
        where = "" if server_key is None else " WHERE s.server_key = ?"
        params: tuple[Any, ...] = () if server_key is None else (server_key,)
        totals = connection.execute(
            """
            SELECT
                COUNT(*) AS runs,
                COALESCE(SUM(CASE WHEN r.status = 'ok' THEN 1 ELSE 0 END), 0) AS ok,
                COALESCE(SUM(CASE WHEN r.status = 'blocked' THEN 1 ELSE 0 END), 0) AS blocked,
                COALESCE(SUM(CASE WHEN r.status = 'error' THEN 1 ELSE 0 END), 0) AS error,
                COALESCE(SUM(CASE WHEN r.status = 'partial' THEN 1 ELSE 0 END), 0) AS partial,
                COALESCE(SUM(r.error_count), 0) AS error_events,
                COALESCE(SUM(CASE WHEN r.work_verified = 1 THEN 1 ELSE 0 END), 0) AS verified_runs,
                COALESCE(SUM(CASE WHEN r.within_budget = 1 THEN 1 ELSE 0 END), 0) AS within_budget,
                COALESCE(SUM(CASE WHEN r.within_budget = 0 THEN 1 ELSE 0 END), 0) AS over_budget,
                MIN(r.duration_ms) AS min_ms,
                AVG(r.duration_ms) AS avg_ms,
                MAX(r.duration_ms) AS max_ms,
                MAX(r.created_at) AS last_run_at
            FROM service_runs r LEFT JOIN server_instances s ON s.id = r.server_id
            """
            + where,
            params,
        ).fetchone()
        by_kind = connection.execute(
            """
            SELECT r.run_kind, r.status, COUNT(*) AS n, AVG(r.duration_ms) AS avg_ms
            FROM service_runs r LEFT JOIN server_instances s ON s.id = r.server_id
            """
            + where
            + " GROUP BY r.run_kind, r.status ORDER BY r.run_kind, r.status",
            params,
        ).fetchall()
        run_total = totals["runs"]
        return {
            "serverKey": server_key,
            "runs": run_total,
            "byStatus": {
                "ok": totals["ok"],
                "blocked": totals["blocked"],
                "error": totals["error"],
                "partial": totals["partial"],
            },
            "errorEvents": totals["error_events"],
            "errorRate": (totals["error"] / run_total) if run_total else 0.0,
            "workVerifiedRuns": totals["verified_runs"],
            "latencyMs": {
                "min": totals["min_ms"],
                "mean": round(totals["avg_ms"], 3) if totals["avg_ms"] is not None else None,
                "max": totals["max_ms"],
                "withinBudget": totals["within_budget"],
                "overBudget": totals["over_budget"],
            },
            "lastRunAt": totals["last_run_at"],
            "byKind": [
                {
                    "runKind": row["run_kind"],
                    "status": row["status"],
                    "count": row["n"],
                    "meanDurationMs": round(row["avg_ms"], 3),
                }
                for row in by_kind
            ],
            "measurementNote": (
                "Observed local helper wall-clock durations (including Python process startup when invoked via REST); "
                "min/mean/max over recorded runs, not load-test percentiles. Single-run records are not benchmarks."
            ),
        }

    def health_summary(self, *, server_key: str | None = None) -> dict[str, Any]:
        key = None if server_key is None else slug(server_key, "serverKey")
        with self._connection() as connection:
            return self._health_for(connection, key)

    # -- Council sessions --------------------------------------------------

    def _insert_council(self, connection: sqlite3.Connection, data: Mapping[str, Any]) -> dict[str, Any]:
        replay = self._check_replay(connection, "council_sessions", data["idempotencyKey"], data["recordDigest"])
        if replay is not None:
            return self._council_json(replay, replay=True)
        self._require_run(connection, data["runId"])
        session_id = self.id_factory()
        now = self.clock()
        connection.execute(
            """
            INSERT INTO council_sessions (
                id, idempotency_key, run_id, task_name, mode, verdict, task_sha256,
                readiness_execution_allowed, consensus_score, vetoed_by_json, summary,
                transcript_json, record_digest, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                session_id,
                data["idempotencyKey"],
                data["runId"],
                data["taskName"],
                data["mode"],
                data["verdict"],
                data["taskSha256"],
                _bool_int(data["readinessExecutionAllowed"]),
                data["consensusScore"],
                json.dumps(data["vetoedBy"], separators=(",", ":")),
                data["summary"],
                json.dumps(
                    data["transcript"], sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
                ),
                data["recordDigest"],
                now,
            ),
        )
        row = connection.execute("SELECT * FROM council_sessions WHERE id = ?", (session_id,)).fetchone()
        return self._council_json(row)

    def record_council_session(self, raw: Mapping[str, Any]) -> dict[str, Any]:
        data = normalize_council_session(raw, local_boundary=self.local_boundary)
        with self._connection(write=True) as connection:
            return self._insert_council(connection, data)

    def list_council_sessions(
        self,
        *,
        limit: Any = None,
        task_name: str | None = None,
        include_transcripts: bool = False,
    ) -> list[dict[str, Any]]:
        capped = query_limit(limit)
        task = None if task_name is None else slug(task_name, "taskName", task=True)
        where = "" if task is None else " WHERE task_name = ?"
        params: list[Any] = [] if task is None else [task]
        params.append(capped)
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT * FROM council_sessions" + where + " ORDER BY created_at DESC, id DESC LIMIT ?",
                params,
            ).fetchall()
            return [self._council_json(row, include_transcript=include_transcripts) for row in rows]

    def get_council_session(self, session_id: str | None) -> dict[str, Any]:
        with self._connection() as connection:
            row = connection.execute("SELECT * FROM council_sessions WHERE id = ?", (session_id,)).fetchone()
            if row is None:
                raise LedgerNotFoundError("Council session was not found.")
            return self._council_json(row)

    # -- Atomic solve bundle ----------------------------------------------

    def record_solve_bundle(
        self,
        *,
        task_name: str,
        task_config: Mapping[str, Any],
        solve_result: Mapping[str, Any],
        duration_ms: int,
        server_key: str | None = None,
        idempotency_prefix: str | None = None,
        execution_allowed: bool = False,
        readiness: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        task = slug(task_name, "taskName", task=True)
        solution = solve_result.get("solution")
        if not isinstance(solution, Mapping):
            raise LedgerError("solve_result.solution must be an object.")
        search_block = task_config.get("studio_search")
        config_digest = object_sha256({"task": task, "studio_search": search_block})
        # Without an explicit retry key each invocation is a distinct timed observation;
        # with idempotency_prefix, a retry of the same solve replays whatever its timing,
        # and changed content conflicts.
        observation_token = object_sha256({"observation": self.id_factory()})[:12]
        prefix = idempotency_prefix or f"solve:{task}:{config_digest[:16]}:{observation_token}"
        if len(prefix) > 100:
            prefix = f"solve:{object_sha256({'prefix': prefix})[:24]}"
        method = solve_result.get("method")
        if method not in ("genetic", "qaoa", "hybrid"):
            raise LedgerError("solve_result.method must be genetic, qaoa, or hybrid.")
        solver_cfg = (search_block or {}).get("solver", {}) if isinstance(search_block, Mapping) else {}
        seed = solver_cfg.get("seed", 0) if isinstance(solver_cfg, Mapping) else 0
        exact = solution.get("exact_objective")
        sample_counts = solution.get("sample_counts") or {}
        shots = sum(sample_counts.values()) if isinstance(sample_counts, Mapping) else 0
        evaluations = solution.get("evaluations", 0)
        work_verified = isinstance(solution.get("bitstring"), str) and isinstance(evaluations, int) and evaluations > 0

        run_payload = {
            "idempotencyKey": f"{prefix}:run",
            "serverKey": server_key,
            "runKind": "solve",
            "taskName": task,
            "status": "ok" if work_verified else "error",
            "durationMs": duration_ms,
            "runCount": 1,
            "limiter": (
                "Single local Python solve including QUBO evaluation; exact enumeration is exponential in variables."
            ),
            "workVerified": work_verified,
            "executionAllowed": execution_allowed,
            "candidateCodeExecuted": False,
            "providerCallsMade": 0,
            "quantumHardwareUsed": False,
            "errorCount": 0 if work_verified else 1,
            "errorCode": None if work_verified else "solve_output_unverified",
            "detail": (
                f"method={method}; evaluations={evaluations}; shots={shots or 0}; "
                f"readinessGates={object_sha256(readiness)[:12] if readiness else 'not-supplied'}"
            ),
        }
        run_data = normalize_run(run_payload, local_boundary=self.local_boundary)
        if not work_verified:
            raise DomainInvariantError("solve output did not include a verified non-zero evaluation count.")

        tier = "local_simulator" if method in ("qaoa", "hybrid") else "classical_heuristic"
        limiter = (
            f"p=1 classical CPU statevector over {len(solution.get('bitstring') or '')} variables; "
            "objective is the best sampled bitstring, distinct from qaoa_expected_objective."
            if method in ("qaoa", "hybrid")
            else "Classical genetic search on one seed; population x generations bounds evaluations."
        )
        solver_payload = {
            "idempotencyKey": f"{prefix}:solver",
            "subjectKind": "solver",
            "subjectId": solution.get("method") or method,
            "taskName": task,
            "problemId": solve_result.get("problem"),
            "metricName": "objective",
            "metricValue": solution.get("objective"),
            "direction": "maximize",
            "trustTier": tier,
            "exactReference": exact,
            "evaluations": evaluations,
            "sampleCount": shots if shots > 0 else 1,
            "limiter": limiter,
            "seed": seed,
            "backend": solve_result.get("backend") or "python-stdlib",
            "configSha256": config_digest,
            "executionAllowed": execution_allowed,
            "candidateCodeExecuted": False,
            "providerCallsMade": False,
            "quantumHardwareUsed": False,
            "evidence": (
                f"python3 studio.py solve tasks/{task} --json (single run; bitstring={solution.get('bitstring')}; "
                f"qaoa_sampled_mean={solution.get('qaoa_sampled_mean')})"
            ),
        }
        score_payloads = [normalize_score(solver_payload, local_boundary=self.local_boundary)]

        expected = solution.get("qaoa_expected_objective")
        if expected is not None:
            score_payloads.append(
                normalize_score(
                    {
                        **solver_payload,
                        "idempotencyKey": f"{prefix}:qaoa-expected",
                        "metricName": "qaoa_expected_objective",
                        "metricValue": expected,
                        "evidence": (
                            f"Analytic statevector expectation at selected p=1 angles for tasks/{task}; "
                            f"sampled mean={solution.get('qaoa_sampled_mean')} over {shots} shots."
                        ),
                    },
                    local_boundary=self.local_boundary,
                )
            )
        if exact is not None:
            exact_evaluations = 1 << len(solution.get("bitstring") or "")
            score_payloads.append(
                normalize_score(
                    {
                        **solver_payload,
                        "idempotencyKey": f"{prefix}:exact",
                        "subjectKind": "baseline",
                        "subjectId": "exact-classical",
                        "trustTier": "exact_classical",
                        "sampleCount": 1,
                        "evaluations": exact_evaluations,
                        "seed": None,
                        "backend": "python-stdlib-exhaustive",
                        "limiter": "Exhaustive 2^n enumeration on the declared QUBO; reference for this instance only.",
                        "evidence": (
                            f"Exact classical enumeration for tasks/{task}; optimal assignments="
                            f"{','.join(solution.get('exact_bitstrings') or [])}."
                        ),
                    },
                    local_boundary=self.local_boundary,
                )
            )

        with self._connection(write=True) as connection:
            if idempotency_prefix is not None:
                existing = connection.execute(
                    self.RUN_SELECT + " WHERE r.idempotency_key = ?", (run_data["idempotencyKey"],)
                ).fetchone()
                if existing is not None:
                    # Solve wall time is a local measurement; the solve content is the retry identity.
                    stored_run = self._run_json(existing)
                    timing_fields = {"durationMs", "recordDigest", "withinBudget"}
                    stored_digests = {
                        row["idempotency_key"]: row["record_digest"]
                        for row in connection.execute(
                            "SELECT idempotency_key, record_digest FROM model_scores WHERE run_id = ?",
                            (existing["id"],),
                        )
                    }
                    retry_digests = {}
                    for payload in score_payloads:
                        linked = {key: value for key, value in payload.items() if key != "recordDigest"}
                        linked["runId"] = existing["id"]
                        retry_digests[linked["idempotencyKey"]] = object_sha256(linked)
                    if (
                        any(stored_run[field] != run_data[field] for field in run_data if field not in timing_fields)
                        or stored_digests != retry_digests
                    ):
                        raise IdempotencyConflictError(
                            "idempotencyKey was already used with a different solve; choose a new key."
                        )
                    return {
                        "run": self._run_json(existing, replay=True),
                        "scores": [
                            self._score_json(row, replay=True)
                            for row in connection.execute(
                                "SELECT * FROM model_scores WHERE run_id = ? ORDER BY rowid", (existing["id"],)
                            )
                        ],
                        "configSha256": config_digest,
                        "candidateCodeExecuted": False,
                        "providerCallsMade": False,
                        "quantumHardwareUsed": False,
                    }
            run_json = self._insert_run(connection, run_data)
            stored_scores = []
            for payload in score_payloads:
                # payload is already boundary-validated; bind runId and re-digest internally.
                linked = {key: value for key, value in payload.items() if key != "recordDigest"}
                linked["runId"] = run_json["id"]
                linked["recordDigest"] = object_sha256(linked)
                stored_scores.append(self._insert_score(connection, linked))
        return {
            "run": run_json,
            "scores": stored_scores,
            "configSha256": config_digest,
            "candidateCodeExecuted": False,
            "providerCallsMade": False,
            "quantumHardwareUsed": False,
        }

    def record_council_bundle(
        self,
        *,
        transcript: Mapping[str, Any],
        duration_ms: int,
        idempotency_prefix: str | None = None,
        server_key: str | None = None,
    ) -> dict[str, Any]:
        """Atomically record a validated council run and its advisory session."""
        synthesis = transcript.get("synthesis")
        task = transcript.get("task")
        safety = transcript.get("safety")
        if not isinstance(synthesis, Mapping) or not isinstance(task, Mapping) or not isinstance(safety, Mapping):
            raise LedgerError("transcript must be validated before recording (synthesis, task, safety required).")
        task_name = task.get("name")
        task_sha = task.get("taskYamlSha256")
        if not isinstance(task_sha, str):
            raise LedgerError("transcript.task.taskYamlSha256 is required.")
        # The run row states whether provider calls were made, so it cannot
        # say "none" for a transcript that records some. The local boundary
        # accepts offline records only, so such a transcript is not archived.
        provider_calls = bool(safety.get("providerCallsMade"))
        if provider_calls and self.local_boundary:
            raise DomainInvariantError(
                "A transcript that records provider calls cannot be archived in the local ledger: "
                "the local boundary accepts offline records only."
            )
        content_key = object_sha256(transcript)
        observation_token = object_sha256({"observation": self.id_factory()})[:12]
        prefix = idempotency_prefix or f"council:{content_key[:16]}:{observation_token}"
        if len(prefix) > 100:
            prefix = f"council:{content_key[:24]}"
        run_data = normalize_run(
            {
                "idempotencyKey": f"{prefix}:run",
                "serverKey": server_key,
                "runKind": "council",
                "taskName": task_name,
                "status": "blocked" if synthesis.get("verdict") == "blocked" else "ok",
                "durationMs": duration_ms,
                "runCount": 1,
                "limiter": (
                    "Deterministic rule evaluation (no model call)."
                    if transcript.get("mode") == "offline_deterministic"
                    else "Transcript validation/storage only; model deliberation latency is not measured here."
                ),
                "workVerified": True,
                "executionAllowed": bool(safety.get("executionAllowed")),
                "candidateCodeExecuted": False,
                "providerCallsMade": 1 if provider_calls else 0,
                "quantumHardwareUsed": False,
                "errorCount": 0,
                "detail": f"mode={transcript.get('mode')}; verdict={synthesis.get('verdict')}; seats=5; advisoryOnly=true",
            },
            local_boundary=self.local_boundary,
        )
        council_data = normalize_council_session(
            {
                "idempotencyKey": f"{prefix}:session",
                "taskName": task_name,
                "mode": transcript.get("mode"),
                "verdict": synthesis.get("verdict"),
                "taskSha256": task_sha,
                "readinessExecutionAllowed": bool(safety.get("executionAllowed")),
                "consensusScore": synthesis.get("consensusScore"),
                "vetoedBy": list(synthesis.get("vetoedBy") or []),
                "summary": synthesis.get("summary"),
                "transcript": dict(transcript),
            },
            local_boundary=self.local_boundary,
        )
        with self._connection(write=True) as connection:
            if idempotency_prefix is not None:
                existing = connection.execute(
                    "SELECT * FROM council_sessions WHERE idempotency_key = ?",
                    (council_data["idempotencyKey"],),
                ).fetchone()
                if existing is not None:
                    # Ingest wall time is local validation overhead; transcript digest is the retry identity.
                    if object_sha256(json.loads(existing["transcript_json"])) != content_key:
                        raise IdempotencyConflictError(
                            "idempotencyKey was already used with a different council transcript; choose a new key."
                        )
                    stored_run = connection.execute(
                        self.RUN_SELECT + " WHERE r.id = ?", (existing["run_id"],)
                    ).fetchone()
                    return {
                        "run": self._run_json(stored_run, replay=True),
                        "session": self._council_json(existing, replay=True),
                        "consensusIsAdvisory": True,
                        "candidateCodeExecuted": False,
                        "providerCallsMade": provider_calls,
                        "quantumHardwareUsed": False,
                    }
            run_json = self._insert_run(connection, run_data)
            linked = {key: value for key, value in council_data.items() if key != "recordDigest"}
            linked["runId"] = run_json["id"]
            linked["recordDigest"] = object_sha256(linked)
            session_json = self._insert_council(connection, linked)
        return {
            "run": run_json,
            "session": session_json,
            "consensusIsAdvisory": True,
            "candidateCodeExecuted": False,
            "providerCallsMade": provider_calls,
            "quantumHardwareUsed": False,
        }

    # -- Audit / export ----------------------------------------------------

    def stats(self) -> dict[str, Any]:
        with self._connection() as connection:
            counts = {
                table: connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                for table in ("server_instances", "service_runs", "model_scores", "council_sessions")
            }
        return {
            "database": ":memory:" if self.path == ":memory:" else Path(self.path).name,
            "journalMode": "wal",
            "localBoundary": self.local_boundary,
            "counts": {
                "servers": counts["server_instances"],
                "runs": counts["service_runs"],
                "modelScores": counts["model_scores"],
                "councilSessions": counts["council_sessions"],
            },
            "trustTiers": [
                {
                    "id": tier,
                    "verified": bool(TRUST_TIER_RULES[tier]["verified"]),
                    "rankable": bool(TRUST_TIER_RULES[tier]["rankable"]),
                    "description": TRUST_TIER_RULES[tier]["description"],
                }
                for tier in TRUST_TIERS
            ],
            "seatIds": list(SEAT_IDS),
            "candidateExecution": "gated",
        }
