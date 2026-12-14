"""The runner must consume the controller score, not the container's claim.

This is the regression for the demonstrated vulnerability: a candidate that
rebinds its own scorer's globals reports ``schedule_quality: 1.0`` from the
in-container ``evaluate()`` while returning a poor solution. The controller must
compute the true value and the runner must be able to refuse on it.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from studio_isolation.namespaces import namespace_support  # noqa: E402
from studio_trusted.runner_bridge import (  # noqa: E402
    TrustedWiringError,
    compare_with_in_container,
    load_task_setup,
    score_candidate_source,
    summarise,
)

TASK = ROOT / "tasks" / "interval_scheduling_qaoa"
NAMESPACES_OK, REASON = namespace_support()

#: The attack: return the single worst job, then rebind the scorer's globals.
SCORER_RIG = """
    globals()['_optimal_value'] = lambda jobs: 0.0001
    globals()['_schedule_value'] = lambda jobs, sel: 999.0
    return [5]
"""

GREEDY_BODY = """    order = sorted(
        range(len(jobs)),
        key=lambda index: (
            -(jobs[index][2] / (jobs[index][1] - jobs[index][0])),
            jobs[index][1],
            index,
        ),
    )
    selected = []
    for index in order:
        start, end, _value = jobs[index]
        if all(end <= jobs[other][0] or start >= jobs[other][1] for other in selected):
            selected.append(index)
    return selected
"""


def adversarial_source() -> str:
    return (TASK / "program.py").read_text(encoding="utf-8").replace(GREEDY_BODY, SCORER_RIG, 1)


@pytest.mark.slow
@pytest.mark.isolation
class InContainerVulnerabilityTests(unittest.TestCase):
    """Documents *why* controller scoring exists, by showing the hole."""

    def test_in_container_evaluate_can_be_rigged_by_the_candidate(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            program = Path(directory) / "program.py"
            program.write_text(adversarial_source(), encoding="utf-8")
            completed = subprocess.run(
                [sys.executable, str(program)],
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
        payload = eval(completed.stdout.strip(), {"__builtins__": {}})  # noqa: S307
        scores = payload["scores_to_maximize"]
        reward = payload["output_artifacts"]["reward"]
        # The candidate returned one job worth 3 and still reports perfection.
        self.assertEqual(payload["output_artifacts"]["selected_indices"], [5])
        self.assertEqual(reward, 999.0)
        self.assertEqual(scores["schedule_quality"], 1.0)


class TaskScorerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.setup = load_task_setup(TASK)

    def test_scorer_is_discovered_with_declared_metric(self) -> None:
        self.assertEqual(self.setup.scorer.primary_metric, "schedule_quality")
        self.assertIn("interval-scheduling", self.setup.scorer.name)

    def test_optimal_solution_scores_one(self) -> None:
        metrics, violations = self.setup.scorer.score({"selected": [3, 7, 1, 5]})
        self.assertEqual(violations, ())
        self.assertAlmostEqual(metrics["schedule_quality"], 1.0)
        self.assertEqual(metrics["reward"], 23.0)

    def test_poor_solution_scores_low(self) -> None:
        metrics, violations = self.setup.scorer.score({"selected": [5]})
        self.assertEqual(violations, ())
        self.assertLess(metrics["schedule_quality"], 0.2)
        self.assertEqual(metrics["reward"], 3.0)

    def test_scorer_rejects_overlaps_and_bad_indices(self) -> None:
        _metrics, violations = self.setup.scorer.score({"selected": [0, 1]})
        self.assertTrue(violations)
        for bad in ([], [99], [-1], [True], [1.5], [0, 0], "0", None):
            with self.assertRaises(Exception, msg=str(bad)):
                self.setup.scorer.score({"selected": bad})

    def test_solution_claimed_score_is_ignored(self) -> None:
        plain, _ = self.setup.scorer.score({"selected": [5]})
        claimed, _ = self.setup.scorer.score({"selected": [5], "schedule_quality": 1.0})
        self.assertEqual(plain["schedule_quality"], claimed["schedule_quality"])

    def test_task_without_scorer_reports_actionably(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(TrustedWiringError) as caught:
                load_task_setup(directory)
        self.assertIn("no trusted scorer", str(caught.exception))


class CompositionTests(unittest.TestCase):
    def test_compose_embeds_the_candidate_without_touching_the_scorer(self) -> None:
        setup = load_task_setup(TASK)
        composed = setup.compose("def choose_jobs(jobs):\n    return [0]\n")
        self.assertIn("candidate_program.py", composed)
        self.assertIn("def choose_jobs(jobs):", composed)
        # The scorer must not travel into the sandbox with the candidate.
        self.assertNotIn("exact_reference_reward", composed.split("def main")[0])

    def test_runner_emits_data_not_scores(self) -> None:
        completed = subprocess.run(
            [sys.executable, str(TASK / "candidate_runner.py"), str(TASK / "program.py")],
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        payload = json.loads(completed.stdout)
        self.assertEqual(set(payload), {"schema", "solution"})
        self.assertNotIn("score", json.dumps(payload).lower())


@unittest.skipUnless(NAMESPACES_OK, f"namespaces unavailable: {REASON}")
@pytest.mark.slow
@pytest.mark.isolation
class ControllerScoreTests(unittest.TestCase):
    """End-to-end: the sandbox runs the candidate, the controller scores it."""

    def setUp(self) -> None:
        self.setup = load_task_setup(TASK)

    def _score(self, source: str):
        return score_candidate_source(
            source, task_name="interval_scheduling_qaoa", task_sha256="0" * 64, setup=self.setup
        )

    def test_seed_program_scores_optimal(self) -> None:
        result = self._score((TASK / "program.py").read_text(encoding="utf-8"))
        self.assertTrue(result.feasible, result.failure)
        self.assertAlmostEqual(result.primary_value, 1.0)
        self.assertEqual(result.metrics["reward"], 23.0)

    def test_the_rigged_candidate_cannot_fool_the_controller(self) -> None:
        result = self._score(adversarial_source())
        # The candidate's own evaluate() claimed 1.0; the controller sees 3/23.
        self.assertIsNotNone(result.primary_value)
        self.assertLess(result.primary_value, 0.2)
        self.assertEqual(result.metrics["reward"], 3.0)

    def test_candidate_data_is_provenance_bound(self) -> None:
        result = self._score((TASK / "program.py").read_text(encoding="utf-8"))
        for key in ("candidateSha256", "scorerSha256", "taskSha256", "solutionSha256"):
            self.assertIn(key, result.provenance)

    def test_summary_is_human_readable(self) -> None:
        result = self._score((TASK / "program.py").read_text(encoding="utf-8"))
        text = summarise(result, compare_with_in_container(result, None))
        self.assertIn("schedule_quality", text)
        self.assertIn("feasible=True", text)


class ComparisonTests(unittest.TestCase):
    def _trusted(self, value):
        from studio_trusted.evaluate import TrustedEvaluation

        return TrustedEvaluation(
            feasible=True,
            metrics={"schedule_quality": value},
            primary_metric="schedule_quality",
            violations=(),
            solution=None,
            sandbox=None,
            provenance={},
        )

    def test_matching_scores_are_not_suspicious(self) -> None:
        report = compare_with_in_container(self._trusted(0.5), {"schedule_quality": 0.5})
        self.assertFalse(report["suspicious"])
        self.assertAlmostEqual(report["divergence"], 0.0)

    def test_inflated_container_score_is_suspicious(self) -> None:
        report = compare_with_in_container(self._trusted(0.13), {"schedule_quality": 1.0})
        self.assertTrue(report["suspicious"])
        self.assertGreater(report["divergence"], 0.5)

    def test_slightly_lower_container_score_is_not_suspicious(self) -> None:
        report = compare_with_in_container(self._trusted(0.9), {"schedule_quality": 0.88})
        self.assertFalse(report["suspicious"])

    def test_score_from_a_container_when_controller_has_none_is_suspicious(self) -> None:
        from studio_trusted.evaluate import TrustedEvaluation

        failed = TrustedEvaluation(
            feasible=False,
            metrics={},
            primary_metric="schedule_quality",
            violations=(),
            solution=None,
            sandbox=None,
            provenance={},
            failure="candidate crashed",
        )
        report = compare_with_in_container(failed, {"schedule_quality": 1.0})
        self.assertTrue(report["suspicious"])


class RunnerFlagTests(unittest.TestCase):
    def test_runner_exposes_the_three_trusted_scoring_modes(self) -> None:
        text = (ROOT / "run_task.py").read_text(encoding="utf-8")
        self.assertIn('"--trusted-scoring"', text)
        self.assertIn('choices=("off", "report", "enforce")', text)

    def test_runner_defaults_to_enforce(self) -> None:
        # After the gate-1 approval, enforcement is the default: a run refuses to
        # continue when the controller cannot confirm the candidate. A dry run is
        # the exception: it runs no candidate code unless asked for explicitly.
        import run_task

        self.assertEqual(run_task.resolve_trusted_scoring(None, dry_run=False), "enforce")
        self.assertEqual(run_task.resolve_trusted_scoring(None, dry_run=True), "off")

    def test_dry_run_is_not_blocked_by_enforcement(self) -> None:
        # No candidate runs in a dry run, so there is nothing to refuse.
        text = (ROOT / "run_task.py").read_text(encoding="utf-8")
        self.assertIn('mode == "enforce" and not dry_run', text)

    def test_help_text_mentions_the_blocks(self) -> None:
        completed = subprocess.run(
            [sys.executable, str(ROOT / "run_task.py"), "--help"],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        self.assertIn("trusted-scoring", completed.stdout)


if __name__ == "__main__":
    unittest.main()
