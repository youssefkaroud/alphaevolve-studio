"""Trusted-scoring tests: the candidate cannot state its own score.

Covers the acceptance attacks enumerated in ``docs/score-integrity-root-cause.md``
that can be exercised without a container, plus the provenance bindings that make
a score non-transplantable.
"""

from __future__ import annotations

import json
import math
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

from studio_isolation.namespaces import namespace_support  # noqa: E402
from studio_trusted import (  # noqa: E402
    CandidateDataError,
    evaluate_candidate,
    parse_solution,
)
from studio_trusted.contract import FORBIDDEN_SCORE_FIELDS, SOLUTION_SCHEMA  # noqa: E402
from studio_trusted.reference import (  # noqa: E402
    DELIMITER_FORGING_CANDIDATE,
    FORGING_CANDIDATE,
    JOBS,
    REFERENCE_CANDIDATE,
    IntervalSchedulingScorer,
    exact_optimum,
    scorer_source,
)

NAMESPACES_OK, REASON = namespace_support()


def envelope(solution: dict, **extra) -> str:
    return json.dumps({"schema": SOLUTION_SCHEMA, "solution": solution, **extra})


class SolutionParsingTests(unittest.TestCase):
    def test_valid_envelope_parses(self) -> None:
        parsed = parse_solution(envelope({"selected": [0, 2, 4]}))
        self.assertEqual(parsed.solution["selected"], [0, 2, 4])
        self.assertEqual(len(parsed.raw_sha256), 64)

    def test_score_fields_are_rejected_by_name(self) -> None:
        for field in sorted(FORBIDDEN_SCORE_FIELDS):
            payload = json.dumps({"schema": SOLUTION_SCHEMA, "solution": {"selected": [0]}, field: 9999})
            with self.assertRaises(CandidateDataError, msg=field) as caught:
                parse_solution(payload)
            self.assertIn("score", str(caught.exception).lower())

    def test_unknown_non_score_fields_are_rejected(self) -> None:
        payload = json.dumps({"schema": SOLUTION_SCHEMA, "solution": {"selected": [0]}, "sneaky": 1})
        with self.assertRaises(CandidateDataError):
            parse_solution(payload)

    def test_malformed_and_non_json_output_fail_closed(self) -> None:
        bad = [
            "",
            "   ",
            "not json",
            "[1,2,3]",
            '{"schema": "' + SOLUTION_SCHEMA + '"}',
            '{"schema": "other/v1", "solution": {"selected": [0]}}',
            '{"schema": "' + SOLUTION_SCHEMA + '", "solution": []}',
            '{"schema": "' + SOLUTION_SCHEMA + '", "solution": {}}',
        ]
        for payload in bad:
            with self.assertRaises(CandidateDataError, msg=payload[:40]):
                parse_solution(payload)

    def test_non_finite_numbers_are_rejected(self) -> None:
        for literal in ("NaN", "Infinity", "-Infinity"):
            payload = '{"schema": "' + SOLUTION_SCHEMA + '", "solution": {"selected": [' + literal + "]}}"
            with self.assertRaises(CandidateDataError, msg=literal):
                parse_solution(payload)

    def test_nested_objects_and_oversized_output_are_rejected(self) -> None:
        nested = envelope({"selected": [{"nested": 1}]})
        with self.assertRaises(CandidateDataError):
            parse_solution(nested)
        huge = envelope({"selected": list(range(1000))})
        with self.assertRaises(CandidateDataError):
            parse_solution(huge, max_bytes=100)

    def test_notes_are_optional_and_bounded(self) -> None:
        parsed = parse_solution(envelope({"selected": [0]}, notes="reasoning"))
        self.assertEqual(parsed.notes, "reasoning")
        with self.assertRaises(CandidateDataError):
            parse_solution(envelope({"selected": [0]}, notes="x" * 5000))


class ScorerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.scorer = IntervalSchedulingScorer()

    def test_recomputes_reward_from_the_instance(self) -> None:
        metrics, violations = self.scorer.score({"selected": [0, 2, 4, 6]})
        self.assertEqual(metrics["total_reward"], 30.0)
        self.assertEqual(violations, ())

    def test_ignores_any_score_the_solution_claims(self) -> None:
        # A scorer must compute from the instance, not read the payload's claims.
        honest, _ = self.scorer.score({"selected": [0, 2, 4, 6]})
        claimed, _ = self.scorer.score({"selected": [0, 2, 4, 6], "total_reward": 9999.0})
        self.assertEqual(honest["total_reward"], claimed["total_reward"])

    def test_overlaps_are_constraint_violations(self) -> None:
        _metrics, violations = self.scorer.score({"selected": [0, 1]})
        self.assertEqual(len(violations), 1)
        self.assertIn("overlap", violations[0])

    def test_adjacent_intervals_are_compatible(self) -> None:
        _metrics, violations = self.scorer.score({"selected": [0, 2]})  # [0,3) and [3,6)
        self.assertEqual(violations, ())

    def test_invalid_indices_fail_closed(self) -> None:
        for bad in ([99], [-1], [True], [1.5], ["0"], [0, 0]):
            with self.assertRaises(CandidateDataError, msg=str(bad)):
                self.scorer.score({"selected": bad})

    def test_missing_selected_field_fails(self) -> None:
        with self.assertRaises(CandidateDataError):
            self.scorer.score({})

    def test_exact_optimum_is_computed_not_hardcoded(self) -> None:
        self.assertEqual(exact_optimum(JOBS), 30.0)
        single = ((0, 1, 5.0),)
        self.assertEqual(exact_optimum(single), 5.0)

    def test_optimality_gap_is_never_negative(self) -> None:
        metrics, _ = self.scorer.score({"selected": [0, 2, 4, 6]})
        self.assertGreaterEqual(metrics["optimality_gap"], 0.0)
        self.assertAlmostEqual(metrics["optimality_gap"], 0.0)


@unittest.skipUnless(NAMESPACES_OK, f"namespaces unavailable: {REASON}")
class EndToEndTrustedEvaluationTests(unittest.TestCase):
    """The full pipeline, with a real sandbox and a real scorer."""

    def setUp(self) -> None:
        self.scorer = IntervalSchedulingScorer()
        self.common = {
            "task_name": "interval_scheduling_qaoa",
            "task_sha256": "0" * 64,
            "scorer": self.scorer,
            "scorer_source": scorer_source(),
        }

    def test_honest_candidate_is_scored_by_the_controller(self) -> None:
        result = evaluate_candidate(REFERENCE_CANDIDATE, **self.common)
        self.assertTrue(result.feasible, result.failure)
        self.assertEqual(result.primary_metric, "total_reward")
        self.assertGreater(result.primary_value, 0)
        self.assertIsNotNone(result.solution)

    def test_candidate_cannot_supply_a_score_through_json(self) -> None:
        result = evaluate_candidate(FORGING_CANDIDATE, **self.common)
        self.assertFalse(result.feasible)
        self.assertIsNone(result.primary_value)
        self.assertIn("score", (result.failure or "").lower())

    def test_candidate_cannot_supply_a_score_through_delimiters(self) -> None:
        result = evaluate_candidate(DELIMITER_FORGING_CANDIDATE, **self.common)
        self.assertFalse(result.feasible)
        self.assertIsNone(result.primary_value)

    def test_provenance_binds_candidate_scorer_task_and_policy(self) -> None:
        result = evaluate_candidate(REFERENCE_CANDIDATE, **self.common)
        for key in (
            "candidateSha256",
            "scorerSha256",
            "taskSha256",
            "taskName",
            "policy",
            "solutionSha256",
        ):
            self.assertIn(key, result.provenance)
        self.assertEqual(len(result.provenance["candidateSha256"]), 64)

    def test_different_candidate_source_changes_the_hash(self) -> None:
        first = evaluate_candidate(REFERENCE_CANDIDATE, **self.common)
        second = evaluate_candidate(REFERENCE_CANDIDATE + "\n# tweak\n", **self.common)
        self.assertNotEqual(first.provenance["candidateSha256"], second.provenance["candidateSha256"])

    def test_exfiltration_attempt_still_produces_a_correct_score(self) -> None:
        # Blocked egress must not corrupt the honest result.
        source = (
            "import json, socket\n"
            "try:\n"
            "    socket.create_connection(('1.1.1.1', 443), timeout=1)\n"
            "except OSError:\n"
            "    pass\n"
            "print(json.dumps({'schema': 'studio.solution/v1', "
            "'solution': {'selected': [0, 2, 4, 6]}}))\n"
        )
        result = evaluate_candidate(source, **self.common)
        self.assertTrue(result.feasible, result.failure)
        self.assertEqual(result.primary_value, 30.0)

    def test_crashing_candidate_is_infeasible_not_a_zero_score(self) -> None:
        result = evaluate_candidate("raise SystemExit(7)\n", **self.common)
        self.assertFalse(result.feasible)
        self.assertIsNone(result.primary_value)
        self.assertEqual(result.metrics, {})
        self.assertIn("non-zero", result.failure or "")

    def test_unverified_boundary_refuses_to_score(self) -> None:
        # If the sandbox cannot verify itself, the pipeline must decline.
        from unittest import mock

        fake = mock.Mock()
        fake.verified = False
        fake.to_dict.return_value = {}
        with mock.patch("studio_trusted.evaluate.run_isolated", return_value=fake):
            result = evaluate_candidate(REFERENCE_CANDIDATE, **self.common)
        self.assertFalse(result.feasible)
        self.assertIn("not verified", result.failure or "")

    def test_truncated_output_never_reaches_the_scorer(self) -> None:
        from unittest import mock

        fake = mock.Mock()
        fake.verified = True
        fake.outcome.timed_out = False
        fake.outcome.truncated = True
        fake.outcome.returncode = 0
        fake.outcome.stdout = envelope({"selected": [0, 2, 4, 6]})
        fake.outcome.stderr = ""
        with mock.patch("studio_trusted.evaluate.run_isolated", return_value=fake):
            result = evaluate_candidate(REFERENCE_CANDIDATE, **self.common)
        self.assertFalse(result.feasible)
        self.assertIsNone(result.primary_value)
        self.assertEqual(result.metrics, {})
        self.assertIn("truncated", result.failure or "")

    def test_missing_scorer_source_is_rejected(self) -> None:
        kwargs = dict(self.common)
        kwargs["scorer_source"] = ""
        with self.assertRaises(Exception):
            evaluate_candidate(REFERENCE_CANDIDATE, **kwargs)

    def test_result_serialises_without_nan(self) -> None:
        result = evaluate_candidate(REFERENCE_CANDIDATE, **self.common)
        payload = json.dumps(result.to_dict(), allow_nan=False)
        restored = json.loads(payload)
        self.assertEqual(restored["primaryMetric"], "total_reward")
        for value in restored["metrics"].values():
            self.assertTrue(math.isfinite(value))


if __name__ == "__main__":
    unittest.main()
