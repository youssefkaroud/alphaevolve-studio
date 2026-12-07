from __future__ import annotations

import importlib.util
import math
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROGRAM = ROOT / "templates" / "scheduling" / "program.py"
spec = importlib.util.spec_from_file_location("scheduling_template", PROGRAM)
if spec is None or spec.loader is None:
    raise RuntimeError(f"Could not load scheduling template: {PROGRAM}")
scheduling = importlib.util.module_from_spec(spec)
spec.loader.exec_module(scheduling)


class SchedulingTemplateTests(unittest.TestCase):
    def test_baseline_is_deterministic_and_returns_valid_scores(self) -> None:
        first = scheduling.evaluate()
        second = scheduling.evaluate()
        self.assertEqual(first, second)
        scores = first["scores_to_maximize"]
        artifacts = first["output_artifacts"]
        self.assertTrue(math.isfinite(scores["schedule_quality"]))
        self.assertGreaterEqual(scores["schedule_quality"], 0.0)
        self.assertLessEqual(scores["schedule_quality"], 1.0)
        self.assertEqual(scores["validity"], 1.0)
        self.assertEqual(artifacts["cases_evaluated"], 16)
        self.assertEqual(artifacts["invalid_cases"], 0)

    def test_schedule_checker_accepts_touching_half_open_intervals(self) -> None:
        jobs = ((0, 2, 5), (2, 4, 7), (1, 3, 50))
        self.assertEqual(scheduling._schedule_value(jobs, [0, 1]), 12)
        self.assertIsNone(scheduling._schedule_value(jobs, [0, 2]))

    def test_schedule_checker_rejects_invalid_indices_and_duplicates(self) -> None:
        jobs = ((0, 2, 5), (2, 4, 7))
        for result in ([True], [-1], [2], [0, 0], "0"):
            with self.subTest(result=result):
                self.assertIsNone(scheduling._schedule_value(jobs, result))


if __name__ == "__main__":
    unittest.main()
