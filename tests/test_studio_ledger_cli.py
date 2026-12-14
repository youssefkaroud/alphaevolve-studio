from __future__ import annotations

import contextlib
import copy
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import studio  # noqa: E402

TASK = "tasks/interval_scheduling_qaoa"


def run_cli(*args: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = studio.main(list(args))
    return code, out.getvalue(), err.getvalue()


class LedgerAndCouncilCliTests(unittest.TestCase):
    def test_solve_record_keeps_stdout_contract_and_persists_observations(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "cli.sqlite3")
            code, plain_out, plain_err = run_cli("solve", TASK, "--json")
            self.assertEqual(code, 0)
            self.assertEqual(plain_err, "")
            self.assertFalse(Path(ROOT / ".studio").exists())

            code, recorded_out, recorded_err = run_cli("solve", TASK, "--json", "--record", "--db", db)
            self.assertEqual(code, 0)
            self.assertEqual(recorded_out, plain_out)
            self.assertIn("3 provenance-bound score(s)", recorded_err)

            code, _, second_err = run_cli("solve", TASK, "--json", "--record", "--db", db)
            self.assertEqual(code, 0)
            self.assertIn("recorded run", second_err)

            code, stats_out, _ = run_cli("ledger", "stats", "--db", db)
            self.assertEqual(code, 0)
            counts = json.loads(stats_out)["counts"]
            self.assertEqual(counts["runs"], 2)
            self.assertEqual(counts["modelScores"], 6)

            code, ranks_out, _ = run_cli(
                "ledger", "rankings", "--task", "interval_scheduling_qaoa", "--metric", "objective", "--db", db
            )
            self.assertEqual(code, 0)
            ranks = {group["trustTier"]: group for group in json.loads(ranks_out)["rankings"]}
            self.assertEqual(set(ranks), {"exact_classical", "local_simulator"})
            self.assertEqual(ranks["exact_classical"]["items"][0]["rank"], 1)
            self.assertEqual(ranks["exact_classical"]["items"][0]["metricValue"], 23.0)
            self.assertTrue(all(item["optimalityGap"] == 0.0 for item in ranks["local_simulator"]["items"]))

            code, summary_out, _ = run_cli("ledger", "score-summary", "--task", "interval_scheduling_qaoa", "--db", db)
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(summary_out)["totalScores"], 6)

            code, health_out, _ = run_cli("ledger", "health", "--db", db)
            self.assertEqual(code, 0)
            health = json.loads(health_out)
            self.assertEqual(health["runs"], 2)
            self.assertEqual(health["errorRate"], 0.0)

    def test_solve_record_with_an_idempotency_key_replays_instead_of_adding_rows(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "retry.sqlite3")
            key = "nightly-2026-12-14"
            code, first_out, first_err = run_cli(
                "solve", TASK, "--json", "--record", "--db", db, "--idempotency-key", key
            )
            self.assertEqual(code, 0, first_err)
            self.assertIn("recorded run", first_err)

            code, second_out, second_err = run_cli(
                "solve", TASK, "--json", "--record", "--db", db, "--idempotency-key", key
            )
            self.assertEqual(code, 0, second_err)
            self.assertEqual(second_out, first_out)
            self.assertIn("replayed run", second_err)
            self.assertNotIn("recorded run", second_err)

            code, stats_out, _ = run_cli("ledger", "stats", "--db", db)
            self.assertEqual(code, 0)
            counts = json.loads(stats_out)["counts"]
            self.assertEqual(counts["runs"], 1)
            self.assertEqual(counts["modelScores"], 3)

            # The same key with a different solve is refused, and adds nothing.
            other = Path(tmp) / "other_task"
            other.mkdir()
            (other / "task.yaml").write_text(
                (ROOT / TASK / "task.yaml")
                .read_text(encoding="utf-8")
                .replace('name: "interval_scheduling_qaoa"', 'name: "other_task"'),
                encoding="utf-8",
            )
            code, _, conflict_err = run_cli(
                "solve", str(other), "--json", "--record", "--db", db, "--idempotency-key", key
            )
            self.assertEqual(code, 2, conflict_err)
            self.assertIn("Ledger rejected solve recording [idempotency_conflict]", conflict_err)
            code, stats_out, _ = run_cli("ledger", "stats", "--db", db)
            counts = json.loads(stats_out)["counts"]
            self.assertEqual(counts["runs"], 1)
            self.assertEqual(counts["modelScores"], 3)

            # Without a key every run is its own observation, as before.
            code, _, third_err = run_cli("solve", TASK, "--json", "--record", "--db", db)
            self.assertEqual(code, 0, third_err)
            self.assertIn("recorded run", third_err)
            code, stats_out, _ = run_cli("ledger", "stats", "--db", db)
            counts = json.loads(stats_out)["counts"]
            self.assertEqual(counts["runs"], 2)
            self.assertEqual(counts["modelScores"], 6)

    def test_solve_idempotency_key_needs_record_and_must_not_be_empty(self) -> None:
        code, out, err = run_cli("solve", TASK, "--json", "--idempotency-key", "nightly-2026-12-14")
        self.assertEqual(code, 2)
        self.assertIn("--idempotency-key needs --record", err)
        self.assertEqual(out, "")

        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "empty.sqlite3")
            code, out, err = run_cli("solve", TASK, "--json", "--record", "--db", db, "--idempotency-key", "   ")
            self.assertEqual(code, 2)
            self.assertIn("--idempotency-key must not be empty", err)
            self.assertEqual(out, "")
            self.assertFalse(Path(db).exists())

    def test_council_offline_veto_prompt_pack_and_architecture_review(self) -> None:
        code, out, err = run_cli("council", TASK, "--solve", "--json")
        self.assertEqual(code, 0, err)
        transcript = json.loads(out)
        self.assertEqual(transcript["synthesis"]["verdict"], "approve_local")
        self.assertEqual(transcript["intent"], "local_solve")

        code, veto_out, _ = run_cli("council", TASK, "--intent", "candidate_execution")
        self.assertEqual(code, 0)
        self.assertIn("Verdict: BLOCKED", veto_out)
        self.assertIn("critic", veto_out)

        code, arch_out, arch_err = run_cli("council", "--intent", "architecture_review", "--json")
        self.assertEqual(code, 0, arch_err)
        arch = json.loads(arch_out)
        votes = {item["seat"]: item["vote"] for item in arch["positions"]}
        self.assertEqual(votes["explorer"], "abstain")
        self.assertEqual(votes["scientist"], "abstain")
        self.assertTrue(arch["synthesis"]["notNecessary"])

        code, md_out, md_err = run_cli("council", TASK, "--prompt-pack", "--markdown")
        self.assertEqual(code, 0, md_err)
        self.assertIn("single-model brief", md_out)
        for seat in ("conductor", "explorer", "scientist", "critic", "arbiter"):
            self.assertIn(f"`{seat}`", md_out)

        code, _, bad_err = run_cli("council", TASK, "--prompt-pack", "--intent", "candidate_execution", "--json")
        self.assertEqual(code, 0, bad_err)

    def test_council_record_ingest_and_gate_escalation_rejection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            db = str(tmp_path / "council.sqlite3")
            code, out, err = run_cli("council", TASK, "--json", "--record", "--db", db)
            self.assertEqual(code, 0, err)
            self.assertIn("advisory only; gates unchanged", err)
            offline = json.loads(out)

            model = copy.deepcopy(offline)
            model["mode"] = "single_model_transcript"
            good_path = tmp_path / "model.json"
            good_path.write_text(json.dumps(model), encoding="utf-8")
            code, ingest_out, ingest_err = run_cli("council-ingest", str(good_path), "--db", db)
            self.assertEqual(code, 0, ingest_err)
            accepted = json.loads(ingest_out)
            self.assertTrue(accepted["accepted"])
            self.assertFalse(accepted["executionAllowed"])
            self.assertTrue(accepted["consensusIsAdvisory"])

            forged = copy.deepcopy(model)
            forged["safety"]["executionAllowed"] = True
            forged["synthesis"]["verdict"] = "approve_local"
            bad_path = tmp_path / "forged.json"
            bad_path.write_text(json.dumps(forged), encoding="utf-8")
            code, _, bad_err = run_cli("council-ingest", str(bad_path), "--db", db)
            self.assertEqual(code, 2)
            self.assertIn("domain_invariant_violation", bad_err)

            code, councils_out, _ = run_cli("ledger", "councils", "--db", db)
            self.assertEqual(code, 0)
            sessions = json.loads(councils_out)
            self.assertEqual(len(sessions), 2)
            self.assertNotIn("transcript", sessions[0])
            code, one_out, _ = run_cli("ledger", "councils", "--session-id", sessions[0]["id"], "--db", db)
            self.assertIn("transcript", json.loads(one_out))

    def test_ledger_json_endpoints_and_secret_rejection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            db = str(tmp_path / "api.sqlite3")
            server_path = tmp_path / "server.json"
            server_path.write_text(
                json.dumps(
                    {
                        "serverKey": "local-studio",
                        "kind": "local_workbench",
                        "displayName": "Loopback Studio",
                        "baseUrl": "http://127.0.0.1:8765",
                        "status": "online",
                    }
                ),
                encoding="utf-8",
            )
            code, upsert_out, err = run_cli("ledger", "server-upsert", "--file", str(server_path), "--db", db)
            self.assertEqual(code, 0, err)
            self.assertEqual(json.loads(upsert_out)["serverKey"], "local-studio")

            run_path = tmp_path / "run.json"
            run_path.write_text(
                json.dumps(
                    {
                        "idempotencyKey": "health:local:1",
                        "serverKey": "local-studio",
                        "runKind": "health_check",
                        "status": "ok",
                        "durationMs": 4,
                        "latencyBudgetMs": 100,
                        "workVerified": True,
                        "limiter": "Loopback HTTP status check; single sample.",
                    }
                ),
                encoding="utf-8",
            )
            code, run_out, err = run_cli("ledger", "run-record", "--file", str(run_path), "--db", db)
            self.assertEqual(code, 0, err)
            run = json.loads(run_out)
            self.assertTrue(run["withinBudget"])

            score_path = tmp_path / "score.json"
            score_path.write_text(
                json.dumps(
                    {
                        "idempotencyKey": "claim:quarantine:1",
                        "runId": run["id"],
                        "subjectKind": "model",
                        "subjectId": "gemini-2-5-flash",
                        "taskName": "sonar_fusion",
                        "metricName": "combined_score",
                        "metricValue": 0.99,
                        "direction": "maximize",
                        "trustTier": "untrusted_candidate_claim",
                        "candidateSha256": "a" * 64,
                        "configSha256": "b" * 64,
                        "backend": "candidate-self-report",
                        "evidence": "Fixture claim for quarantine testing; never ranked.",
                        "limiter": "Candidate-reported only; not controller verified.",
                    }
                ),
                encoding="utf-8",
            )
            code, score_out, err = run_cli("ledger", "score-record", "--file", str(score_path), "--db", db)
            self.assertEqual(code, 0, err)
            self.assertFalse(json.loads(score_out)["rankable"])
            code, rank_out, _ = run_cli(
                "ledger", "rankings", "--task", "sonar_fusion", "--metric", "combined_score", "--db", db
            )
            parsed_rank = json.loads(rank_out)
            self.assertEqual(parsed_rank["rankings"], [])
            self.assertEqual(parsed_rank["excludedNonRankable"][0]["count"], 1)

            secret_path = tmp_path / "secret.json"
            secret_path.write_text(
                json.dumps(
                    {"serverKey": "bad", "kind": "external", "displayName": "x", "apiKey": "sk-live-1234567890abcdef"}
                ),
                encoding="utf-8",
            )
            code, _, secret_err = run_cli("ledger", "server-upsert", "--file", str(secret_path), "--db", db)
            self.assertEqual(code, 2)
            self.assertIn("credential_rejected", secret_err)
            self.assertNotIn("sk-live-", secret_err)

            code, server_out, _ = run_cli("ledger", "servers", "--server-key", "local-studio", "--db", db)
            self.assertEqual(code, 0)
            detail = json.loads(server_out)
            self.assertEqual(len(detail["recentRuns"]), 1)
            self.assertEqual(detail["health"]["runs"], 1)


if __name__ == "__main__":
    unittest.main()
