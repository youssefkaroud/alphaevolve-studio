from __future__ import annotations

import math
import os
import stat
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import studio  # noqa: E402
from studio_ledger import (  # noqa: E402
    CredentialRejectedError,
    DomainInvariantError,
    IdempotencyConflictError,
    LedgerError,
    LedgerNotFoundError,
    LedgerPayloadTooLargeError,
    LedgerStore,
    ReferenceNotFoundError,
    canonical_json,
)
from studio_search.config import parse_studio_search  # noqa: E402
from studio_search.qubo import solve_qubo  # noqa: E402

DIGEST_A = "a" * 64
DIGEST_B = "b" * 64


def score_payload(**overrides):
    payload = {
        "idempotencyKey": "test:score:0001",
        "subjectKind": "solver",
        "subjectId": "qaoa-statevector-p1",
        "taskName": "interval_scheduling_qaoa",
        "problemId": "interval_scheduling_8_jobs",
        "metricName": "objective",
        "metricValue": 23.0,
        "direction": "maximize",
        "trustTier": "local_simulator",
        "exactReference": 23.0,
        "sampleCount": 512,
        "backend": "local-statevector-cpu",
        "configSha256": DIGEST_A,
        "evidence": "Unit fixture; single local run.",
    }
    payload.update(overrides)
    return payload


def run_payload(**overrides):
    payload = {
        "idempotencyKey": "test:run:0001",
        "runKind": "health_check",
        "status": "ok",
        "durationMs": 12,
        "latencyBudgetMs": 50,
        "workVerified": True,
    }
    payload.update(overrides)
    return payload


def server_payload(**overrides):
    payload = {
        "serverKey": "local-workbench",
        "kind": "local_workbench",
        "displayName": "Local workbench",
        "baseUrl": "http://127.0.0.1:8765",
        "version": "0.2.0",
        "status": "online",
        "executionAllowed": False,
    }
    payload.update(overrides)
    return payload


class LedgerDomainAndStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="studio-ledger-test-")
        self.db_path = Path(self.temp.name) / "state" / "ledger.sqlite3"

    def tearDown(self) -> None:
        self.temp.cleanup()

    def open_store(self) -> LedgerStore:
        return LedgerStore(self.db_path)

    def test_server_upsert_and_records_survive_reopen(self) -> None:
        store = self.open_store()
        created = store.register_server(server_payload())
        self.assertTrue(created["created"])
        updated = store.register_server(server_payload(status="degraded", notes="Disk pressure"))
        self.assertFalse(updated["created"])
        self.assertEqual(updated["id"], created["id"])
        self.assertEqual(updated["status"], "degraded")
        self.assertEqual(updated["createdAt"], created["createdAt"])

        run = store.record_run(run_payload(serverKey="local-workbench"))
        self.assertTrue(run["withinBudget"])
        self.assertFalse(run["idempotentReplay"])
        store.record_score(score_payload(runId=run["id"]))
        store.close()

        reopened = self.open_store()
        try:
            self.assertEqual(len(reopened.list_servers()), 1)
            detail = reopened.get_server("local-workbench")
            self.assertEqual(detail["health"]["runs"], 1)
            self.assertEqual(detail["health"]["byStatus"]["ok"], 1)
            self.assertEqual(len(detail["recentRuns"]), 1)
            self.assertEqual(reopened.stats()["counts"]["modelScores"], 1)
        finally:
            reopened.close()
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(self.db_path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(self.db_path.parent.stat().st_mode), 0o700)

    def test_idempotent_replay_and_conflicting_reuse(self) -> None:
        store = self.open_store()
        try:
            first = store.record_run(run_payload())
            second = store.record_run(run_payload())
            self.assertEqual(first["id"], second["id"])
            self.assertTrue(second["idempotentReplay"])
            self.assertEqual(len(store.list_runs()), 1)
            with self.assertRaises(IdempotencyConflictError) as caught:
                store.record_run(run_payload(durationMs=99))
            self.assertEqual(caught.exception.status, 409)

            store.record_score(score_payload())
            replay = store.record_score(score_payload())
            self.assertTrue(replay["idempotentReplay"])
            with self.assertRaises(IdempotencyConflictError):
                store.record_score(score_payload(metricValue=22.0))
            self.assertEqual(len(store.list_scores()), 1)
        finally:
            store.close()

    def test_local_boundary_and_domain_invariants_fail_closed(self) -> None:
        store = self.open_store()
        try:
            with self.assertRaises(DomainInvariantError):
                store.register_server(server_payload(executionAllowed=True))
            with self.assertRaises(DomainInvariantError):
                store.register_server(server_payload(baseUrl="http://203.0.113.10:8080"))
            with self.assertRaises(LedgerError):
                store.register_server(server_payload(baseUrl="https://user:pass@example.com"))
            store.register_server(server_payload(baseUrl="https://scores.example.com/api"))

            with self.assertRaises(ReferenceNotFoundError):
                store.record_run(run_payload(serverKey="missing-server"))
            with self.assertRaises(DomainInvariantError):
                store.record_run(run_payload(workVerified=False))
            with self.assertRaises(DomainInvariantError):
                store.record_run(run_payload(status="error", errorCode=None))
            with self.assertRaises(DomainInvariantError):
                store.record_run(run_payload(status="ok", errorCount=2))
            with self.assertRaises(DomainInvariantError):
                store.record_run(run_payload(candidateCodeExecuted=True))
            with self.assertRaises(DomainInvariantError):
                store.record_run(run_payload(executionAllowed=True))
            with self.assertRaises(DomainInvariantError):
                store.record_run(run_payload(quantumHardwareUsed=True))
            with self.assertRaises(LedgerError):
                store.record_run(run_payload(durationMs=True))

            with self.assertRaises(ReferenceNotFoundError):
                store.record_score(score_payload(runId="00000000-0000-4000-8000-000000000000"))
            with self.assertRaises(DomainInvariantError):
                store.record_score(score_payload(subjectKind="candidate", candidateSha256=None))
            with self.assertRaises(DomainInvariantError):
                store.record_score(score_payload(candidateSha256=DIGEST_B, candidateCodeExecuted=True))
            with self.assertRaises(DomainInvariantError):
                store.record_score(score_payload(trustTier="trusted_rescore", scorerSha256=DIGEST_B))
            with self.assertRaises(DomainInvariantError):
                store.record_score(score_payload(quantumHardwareUsed=True))
            for bad in (math.nan, math.inf, -math.inf, True, "23"):
                with self.assertRaises(LedgerError):
                    store.record_score(score_payload(metricValue=bad))
            # Non-local trusted boundary still enforces scorer provenance.
            with self.assertRaises(DomainInvariantError):
                LedgerStore(":memory:", local_boundary=False).record_score(
                    score_payload(trustTier="trusted_rescore", scorerSha256=None)
                )
            with self.assertRaises(LedgerNotFoundError):
                store.get_server("missing")
            with self.assertRaises(LedgerNotFoundError):
                store.get_council_session("00000000-0000-4000-8000-000000000000")
        finally:
            store.close()

    def test_rankings_are_isolated_by_trust_tier_and_direction(self) -> None:
        store = self.open_store()
        try:
            store.record_score(
                score_payload(
                    idempotencyKey="rank:exact:1",
                    subjectKind="baseline",
                    subjectId="exact-classical",
                    trustTier="exact_classical",
                    metricValue=23.0,
                )
            )
            store.record_score(score_payload(idempotencyKey="rank:sim:1", subjectId="sim-a", metricValue=21.0))
            store.record_score(score_payload(idempotencyKey="rank:sim:2", subjectId="sim-b", metricValue=23.0))
            forged = store.record_score(
                score_payload(
                    idempotencyKey="rank:untrusted:1",
                    subjectKind="candidate",
                    subjectId="forged-candidate",
                    trustTier="untrusted_candidate_claim",
                    candidateSha256=DIGEST_B,
                    metricValue=999999.0,
                )
            )
            self.assertFalse(forged["rankable"])
            self.assertFalse(forged["verified"])
            store.record_score(
                score_payload(
                    idempotencyKey="rank:council:1",
                    subjectKind="council",
                    subjectId="five-seat-council",
                    trustTier="advisory_council",
                    metricValue=1.0,
                )
            )
            store.record_score(
                score_payload(
                    idempotencyKey="rank:min:1",
                    taskName="sonar_fusion",
                    metricName="latency_ms",
                    direction="minimize",
                    trustTier="classical_heuristic",
                    exactReference=None,
                    metricValue=40.0,
                )
            )
            store.record_score(
                score_payload(
                    idempotencyKey="rank:min:2",
                    taskName="sonar_fusion",
                    metricName="latency_ms",
                    direction="minimize",
                    trustTier="classical_heuristic",
                    exactReference=None,
                    metricValue=15.0,
                )
            )

            ranked = store.rank_scores(task_name="interval_scheduling_qaoa")
            by_tier = {group["trustTier"]: group for group in ranked["rankings"]}
            self.assertEqual(set(by_tier), {"exact_classical", "local_simulator"})
            self.assertEqual(
                [item["subjectId"] for item in by_tier["local_simulator"]["items"]],
                ["sim-b", "sim-a"],
            )
            self.assertEqual(
                {item["trustTier"]: item["count"] for item in ranked["excludedNonRankable"]},
                {"advisory_council": 1, "untrusted_candidate_claim": 1},
            )
            all_scores = store.list_scores(task_name="interval_scheduling_qaoa", limit=10)
            self.assertEqual(len(all_scores), 5)
            self.assertEqual(len(store.list_scores(limit=10)), 7)
            minimized = store.rank_scores(task_name="sonar_fusion", metric_name="latency_ms")
            self.assertEqual(
                [item["metricValue"] for item in minimized["rankings"][0]["items"]],
                [15.0, 40.0],
            )
            summary = store.score_summary(task_name="interval_scheduling_qaoa")
            self.assertEqual(summary["totalScores"], 5)
        finally:
            store.close()

    def test_secrets_unknown_fields_and_size_limits_are_rejected_without_echo(self) -> None:
        store = self.open_store()
        secrets = [
            "sk-" + "a" * 30,
            "AIza" + "b" * 30,
            "ghp_" + "c" * 30,
            "GEMINI_API_KEY=" + "d" * 24,
            "postgresql://admin:supersecret@db.example.com:5432/postgres",
            "-----BEGIN PRIVATE KEY-----",
        ]
        try:
            for secret in secrets:
                with self.assertRaises(CredentialRejectedError) as caught:
                    store.record_score(score_payload(evidence=f"leaked {secret}"))
                self.assertNotIn(secret, str(caught.exception))
            for field in ("apiKey", "accessToken", "clientSecret", "password", "command"):
                with self.assertRaises(CredentialRejectedError):
                    store.record_run(run_payload(**{field: "do-not-echo"}))
            with self.assertRaises(LedgerError):
                store.record_run(run_payload(unexpectedField=1))
            with self.assertRaises(LedgerPayloadTooLargeError):
                store.record_run(run_payload(detail="x" * 1001))
            with self.assertRaises(LedgerError):
                store.list_runs(limit=0)
            with self.assertRaises(LedgerError):
                store.list_scores(limit=201)
            with self.assertRaises(LedgerError):
                store.list_scores(limit=True)
            self.assertEqual(store.list_scores(limit="1"), [])
            self.assertNotIn("supersecret", canonical_json(store.stats()))
        finally:
            store.close()

    def test_real_interval_solve_bundle_records_expected_and_exact_separately(self) -> None:
        task_dir = ROOT / "tasks" / "interval_scheduling_qaoa"
        config = studio._load_yaml(task_dir / "task.yaml")
        search = parse_studio_search(config)
        assert search is not None and search.solver is not None
        settings = search.solver
        started = time.perf_counter()
        solution = solve_qubo(
            settings.problem,
            method=settings.method,
            seed=settings.seed,
            shots=settings.shots,
            grid_size=settings.grid_size,
        )
        duration_ms = max(1, int((time.perf_counter() - started) * 1000))
        solve_result = {
            "task": config["name"],
            "problem": settings.problem.name,
            "method": settings.method,
            "backend": "local statevector simulator (classical CPU)",
            "solution": solution.to_dict(),
        }
        store = self.open_store()
        try:
            bundle = store.record_solve_bundle(
                task_name="interval_scheduling_qaoa",
                task_config=config,
                solve_result=solve_result,
                duration_ms=duration_ms,
            )
            self.assertEqual(bundle["run"]["status"], "ok")
            self.assertTrue(bundle["run"]["workVerified"])
            by_metric = {(item["trustTier"], item["metricName"]): item for item in bundle["scores"]}
            self.assertEqual(
                set(by_metric),
                {
                    ("local_simulator", "objective"),
                    ("local_simulator", "qaoa_expected_objective"),
                    ("exact_classical", "objective"),
                },
            )
            self.assertEqual(by_metric[("local_simulator", "objective")]["metricValue"], 23.0)
            self.assertEqual(by_metric[("local_simulator", "objective")]["optimalityGap"], 0.0)
            self.assertEqual(by_metric[("exact_classical", "objective")]["verified"], True)
            self.assertLess(
                by_metric[("local_simulator", "qaoa_expected_objective")]["metricValue"],
                23.0,
            )
            self.assertTrue(all(item["runId"] == bundle["run"]["id"] for item in bundle["scores"]))

            retry_key = "solve:test-interval:v1"
            first_retry = store.record_solve_bundle(
                task_name="interval_scheduling_qaoa",
                task_config=config,
                solve_result=solve_result,
                duration_ms=duration_ms,
                idempotency_prefix=retry_key,
            )
            self.assertFalse(first_retry["run"]["idempotentReplay"])
            replay = store.record_solve_bundle(
                task_name="interval_scheduling_qaoa",
                task_config=config,
                solve_result=solve_result,
                duration_ms=duration_ms,
                idempotency_prefix=retry_key,
            )
            self.assertTrue(replay["run"]["idempotentReplay"])
            # Wall time is a local measurement: a re-timed retry is the same solve, and
            # replays the stored run and scores instead of adding rows.
            retimed = store.record_solve_bundle(
                task_name="interval_scheduling_qaoa",
                task_config=config,
                solve_result=solve_result,
                duration_ms=duration_ms + 3,
                idempotency_prefix=retry_key,
            )
            self.assertTrue(retimed["run"]["idempotentReplay"])
            self.assertEqual(retimed["run"]["id"], first_retry["run"]["id"])
            self.assertEqual(retimed["run"]["durationMs"], duration_ms)
            self.assertEqual(
                [(item["id"], item["metricName"]) for item in retimed["scores"]],
                [(item["id"], item["metricName"]) for item in first_retry["scores"]],
            )
            self.assertTrue(all(item["idempotentReplay"] for item in retimed["scores"]))
            # The same key with a different solve is a conflict.
            changed = {**solve_result, "solution": {**solve_result["solution"], "evaluations": 1_000_001}}
            with self.assertRaises(IdempotencyConflictError):
                store.record_solve_bundle(
                    task_name="interval_scheduling_qaoa",
                    task_config=config,
                    solve_result=changed,
                    duration_ms=duration_ms,
                    idempotency_prefix=retry_key,
                )
            # A fresh observation without an explicit key records its own timing.
            second_observation = store.record_solve_bundle(
                task_name="interval_scheduling_qaoa",
                task_config=config,
                solve_result=solve_result,
                duration_ms=duration_ms + 3,
            )
            self.assertFalse(second_observation["run"]["idempotentReplay"])
            self.assertNotEqual(second_observation["run"]["id"], bundle["run"]["id"])
            self.assertEqual(
                store.stats()["counts"],
                {
                    "servers": 0,
                    "runs": 3,
                    "modelScores": 9,
                    "councilSessions": 0,
                },
            )
            health = store.health_summary()
            self.assertEqual(health["runs"], 3)
            self.assertEqual(health["errorRate"], 0.0)
            self.assertIn("not load-test percentiles", health["measurementNote"])
        finally:
            store.close()

    def test_council_session_constraints(self) -> None:
        store = self.open_store()
        base = {
            "idempotencyKey": "council:test:0001",
            "taskName": "interval_scheduling_qaoa",
            "mode": "offline_deterministic",
            "verdict": "approve_local",
            "taskSha256": DIGEST_A,
            "readinessExecutionAllowed": False,
            "consensusScore": 0.8,
            "vetoedBy": [],
            "summary": "Local solve approved; candidate execution remains gated.",
            "transcript": {"seats": ["conductor", "explorer", "scientist", "critic", "arbiter"]},
        }
        try:
            saved = store.record_council_session(base)
            self.assertTrue(saved["consensusIsAdvisory"])
            self.assertEqual(store.list_council_sessions()[0].get("transcript"), None)
            self.assertNotIn("transcript", store.list_council_sessions()[0])
            self.assertIn("transcript", store.get_council_session(saved["id"]))
            with self.assertRaises(DomainInvariantError):
                store.record_council_session({**base, "idempotencyKey": "council:test:0002", "vetoedBy": ["critic"]})
            with self.assertRaises(DomainInvariantError):
                store.record_council_session(
                    {**base, "idempotencyKey": "council:test:0003", "readinessExecutionAllowed": True}
                )
            with self.assertRaises(DomainInvariantError):
                store.record_council_session({**base, "idempotencyKey": "council:test:0004", "consensusScore": 1.5})
            with self.assertRaises(LedgerError):
                store.record_council_session(
                    {
                        **base,
                        "idempotencyKey": "council:test:0005",
                        "vetoedBy": ["critic", "critic"],
                        "verdict": "blocked",
                    }
                )
        finally:
            store.close()


if __name__ == "__main__":
    unittest.main()
