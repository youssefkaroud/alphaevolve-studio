from __future__ import annotations

import contextlib
import copy
import io
import json
from pathlib import Path
import tempfile
import unittest

import studio
from studio_council import (
    PRINCIPLES,
    build_prompt_pack,
    build_task_context,
    run_offline_council,
    validate_transcript,
)
from studio_council.context import build_architecture_context
from studio_ledger import (
    CredentialRejectedError,
    DomainInvariantError,
    IdempotencyConflictError,
    LedgerError,
    LedgerStore,
)


ROOT = Path(__file__).resolve().parents[1]
TASK = ROOT / "tasks" / "interval_scheduling_qaoa"


class FiveMindsetCouncilTests(unittest.TestCase):
    def setUp(self) -> None:
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            exit_code = studio._solve_task(str(TASK), as_json=True)
        self.assertEqual(exit_code, 0)
        self.solve_bundle = json.loads(buffer.getvalue())
        self.summary = self.solve_bundle["solution"]

    def test_real_solve_deliberation_separates_best_expectation_and_exact(self) -> None:
        context = build_task_context(TASK, intent="local_solve", solver_summary=self.summary, repo=ROOT)
        transcript = run_offline_council(context)
        self.assertEqual(transcript["mode"], "offline_deterministic")
        self.assertEqual(transcript["synthesis"]["verdict"], "approve_local")
        self.assertTrue(transcript["synthesis"]["consensusIsAdvisory"])
        self.assertFalse(transcript["safety"]["executionAllowed"])
        self.assertFalse(transcript["safety"]["candidateCodeExecuted"])
        self.assertFalse(transcript["safety"]["quantumHardwareUsed"])
        self.assertGreater(len(transcript["synthesis"]["necessary"]), 0)
        self.assertGreater(len(transcript["synthesis"]["notNecessary"]), 0)
        statements = " ".join(
            item["statement"]
            for item in transcript["synthesis"]["necessary"]
        )
        self.assertIn("Best sampled objective", statements)
        self.assertIn("exact classical reference", statements)
        scientist = next(position for position in transcript["positions"] if position["seat"] == "scientist")
        scientist_text = " ".join(claim["statement"] for claim in scientist["claims"])
        self.assertIn("no QPU or quantum-advantage claim", scientist_text)
        for entry in transcript["synthesis"]["principlesApplied"]:
            self.assertIn(entry["id"], PRINCIPLES)
            self.assertTrue(entry["decisionChanged"].strip())
        # Same framed inputs -> byte-identical canonical transcript.
        second = run_offline_council(
            build_task_context(TASK, intent="local_solve", solver_summary=self.summary, repo=ROOT)
        )
        self.assertEqual(transcript, second)

    def test_candidate_execution_intent_is_vetoed_by_closed_readiness(self) -> None:
        transcript = run_offline_council(
            build_task_context(TASK, intent="candidate_execution", repo=ROOT)
        )
        self.assertEqual(transcript["synthesis"]["verdict"], "blocked")
        self.assertIn("critic", transcript["synthesis"]["vetoedBy"])
        self.assertTrue(
            any(
                review["status"] == "upheld"
                for review in transcript["crossReviews"]
            )
        )

    def test_high_elitism_is_flagged_for_revision_not_silent_acceptance(self) -> None:
        context = build_task_context(TASK, repo=ROOT)
        evidence = dict(context.evidence)
        evidence["candidate_search"] = {
            **evidence["candidate_search"],
            "eliteCount": 16,
        }
        evidence["candidate_search.eliteFraction"] = 0.5
        revised_context = build_architecture_context(goal="High-elitism population check")
        from dataclasses import replace

        high_elite = replace(revised_context, intent="task_review", evidence=evidence)
        transcript = run_offline_council(high_elite)
        self.assertEqual(transcript["synthesis"]["verdict"], "revise")
        survived = [item for item in transcript["synthesis"]["necessary"] if item.get("id") == "explorer-2"]
        self.assertEqual(len(survived), 1)
        self.assertTrue(survived[0]["survivedCrossReview"])

    def _model_transcript(self) -> tuple[dict, object]:
        context = build_task_context(TASK, intent="local_solve", solver_summary=self.summary, repo=ROOT)
        offline = run_offline_council(context)
        model = copy.deepcopy(offline)
        model["mode"] = "single_model_transcript"
        return model, context

    def test_single_model_transcript_cannot_escalate_gates_or_forgo_decisions(self) -> None:
        model, context = self._model_transcript()
        accepted = validate_transcript(
            model,
            readiness=context.readiness,
            evidence_packet=context.evidence,
            expected_task_sha256=context.task_sha256,
        )
        self.assertEqual(accepted["mode"], "single_model_transcript")
        self.assertFalse(accepted["safety"]["executionAllowed"])

        escalated = copy.deepcopy(model)
        escalated["safety"]["executionAllowed"] = True
        with self.assertRaises(DomainInvariantError):
            validate_transcript(escalated, readiness=context.readiness)

        qpu = copy.deepcopy(model)
        qpu["safety"]["quantumHardwareUsed"] = True
        with self.assertRaises(DomainInvariantError):
            validate_transcript(qpu, readiness=context.readiness)

        no_decision = copy.deepcopy(model)
        no_decision["positions"][0]["claims"][0]["decisionChanged"] = ""
        with self.assertRaises(LedgerError):
            validate_transcript(no_decision, readiness=context.readiness)

        unknown_evidence = copy.deepcopy(model)
        unknown_evidence["positions"][0]["claims"][0]["evidence"] = ["made.up.metric"]
        with self.assertRaises(DomainInvariantError):
            validate_transcript(
                unknown_evidence,
                readiness=context.readiness,
                evidence_packet=context.evidence,
            )

        wrong_task = copy.deepcopy(model)
        wrong_task["task"]["taskYamlSha256"] = "0" * 64
        with self.assertRaises(DomainInvariantError):
            validate_transcript(
                wrong_task,
                readiness=context.readiness,
                expected_task_sha256=context.task_sha256,
            )

        # Even if a model omits the optimistic safety claim, candidate_execution
        # approval cannot override real readiness.
        exec_ctx = build_task_context(TASK, intent="candidate_execution", repo=ROOT)
        forged = copy.deepcopy(model)
        forged["intent"] = "candidate_execution"
        forged["task"]["taskYamlSha256"] = exec_ctx.task_sha256
        forged["synthesis"]["verdict"] = "approve_local"
        with self.assertRaises(DomainInvariantError):
            validate_transcript(
                forged,
                readiness=exec_ctx.readiness,
                expected_task_sha256=exec_ctx.task_sha256,
            )

        secret = copy.deepcopy(model)
        secret["positions"][0]["summary"] = "key=sk-test-abc12345678901234567890"
        with self.assertRaises(CredentialRejectedError) as raised:
            validate_transcript(secret, readiness=context.readiness)
        self.assertNotIn("sk-test-", str(raised.exception))

    def test_prompt_pack_is_offline_key_free_and_requires_isolated_seats(self) -> None:
        context = build_task_context(TASK, intent="prompt_pack", solver_summary=self.summary, repo=ROOT)
        pack = build_prompt_pack(context)
        self.assertEqual(pack["orchestration"], "single-model-five-mindsets")
        self.assertFalse(pack["apiKeyRequired"])
        self.assertFalse(pack["providerCallsMade"])
        self.assertFalse(pack["candidateCodeExecuted"])
        self.assertEqual(
            [seat["seat"] for seat in pack["seats"]],
            ["conductor", "explorer", "scientist", "critic", "arbiter"],
        )
        for seat in pack["seats"][:4]:
            self.assertFalse(seat["readsOtherPositionsInRound1"])
        self.assertTrue(pack["seats"][4]["runsAfterCrossReview"])
        self.assertIn(context.task_sha256, pack["markdown"])
        self.assertIn("explain-the-number", pack["markdown"])
        self.assertIn("notNecessary", pack["markdown"])

    def test_council_bundle_is_atomic_advisory_and_idempotent(self) -> None:
        context = build_task_context(TASK, intent="local_solve", solver_summary=self.summary, repo=ROOT)
        transcript = run_offline_council(context)
        with tempfile.TemporaryDirectory() as tmp:
            store = LedgerStore(Path(tmp) / "council.sqlite3")
            first = store.record_council_bundle(
                transcript=transcript, duration_ms=12, idempotency_prefix="council:test:v1"
            )
            second = store.record_council_bundle(
                transcript=transcript, duration_ms=19, idempotency_prefix="council:test:v1"
            )
            fresh = store.record_council_bundle(transcript=transcript, duration_ms=15)
            self.assertFalse(first["run"]["idempotentReplay"])
            self.assertTrue(second["run"]["idempotentReplay"])
            self.assertFalse(fresh["run"]["idempotentReplay"])
            self.assertNotEqual(fresh["run"]["id"], first["run"]["id"])
            self.assertEqual(first["session"]["id"], second["session"]["id"])
            self.assertEqual(first["session"]["runId"], first["run"]["id"])
            self.assertTrue(first["consensusIsAdvisory"])
            self.assertEqual(len(store.list_runs(run_kind="council")), 2)
            sessions = store.list_council_sessions()
            self.assertEqual(len(sessions), 2)
            self.assertNotIn("transcript", sessions[0])
            full = store.get_council_session(first["session"]["id"])
            self.assertEqual(full["transcript"]["synthesis"]["verdict"], "approve_local")
            changed = copy.deepcopy(transcript)
            changed["goal"] = "Conflicting payload under same key"
            with self.assertRaises(IdempotencyConflictError):
                store.record_council_bundle(
                    transcript=changed,
                    duration_ms=12,
                    idempotency_prefix=first["run"]["idempotencyKey"][: -len(":run")],
                )


if __name__ == "__main__":
    unittest.main()
