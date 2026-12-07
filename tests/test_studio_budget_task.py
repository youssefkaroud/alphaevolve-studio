from __future__ import annotations

import importlib.util
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import run_task  # noqa: E402

TASK_PROGRAM = ROOT / "tasks" / "studio_budget_patch" / "program.py"
_spec = importlib.util.spec_from_file_location("studio_budget_patch_task", TASK_PROGRAM)
if _spec is None or _spec.loader is None:
    raise RuntimeError(f"Could not load self-improvement task: {TASK_PROGRAM}")
_task = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_task)


class StudioBudgetTaskTests(unittest.TestCase):
    def test_seed_evaluator_passes_valid_and_invalid_cases(self) -> None:
        result = _task.evaluate()
        self.assertEqual(result["scores_to_maximize"]["budget_patch_score"], 1.0)
        self.assertEqual(result["output_artifacts"]["valid_cases_passed"], 64)
        self.assertEqual(result["output_artifacts"]["invalid_cases_rejected"], 12)

    def test_production_helper_matches_reference_for_generated_cases(self) -> None:
        for seed in range(64):
            with self.subTest(seed=seed):
                text, budget = _task._make_case(seed)
                expected = _task._reference_patch(text, budget)
                self.assertEqual(run_task.update_budget_text(text, budget), expected)


if __name__ == "__main__":
    unittest.main()
