"""The study-plan example finds the best plan, and its files stay in step."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "study_plan"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import studio  # noqa: E402


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, EXAMPLE / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


make_task = _load("make_task")


class StudyPlanExampleTests(unittest.TestCase):
    def test_the_committed_task_is_what_the_generator_writes(self) -> None:
        self.assertEqual(
            (EXAMPLE / "task.yaml").read_text(encoding="utf-8"),
            make_task.to_yaml(make_task.build_problem()),
        )

    def test_the_example_keeps_the_limits_of_the_search(self) -> None:
        from studio_search import qubo

        self.assertEqual(make_task.MAX_VARIABLES, qubo.MAX_VARIABLES)
        self.assertEqual(make_task.MAX_STEPS, qubo.MAX_GENETIC_WORK)
        self.assertLessEqual(make_task.steps(), make_task.MAX_STEPS)

    def test_twenty_courses_are_accepted(self) -> None:
        extra = tuple((f"Extra {index}", 2, 3) for index in range(5))
        with mock.patch.object(make_task, "COURSES", make_task.COURSES + extra):
            problem = make_task.build_problem()
        variables = 20 + len(make_task.slack_weights())
        self.assertEqual(len(problem["variables"]), variables)
        self.assertEqual(len(problem["quadratic"]), variables * (variables - 1) // 2)

    def test_the_generator_refuses_more_courses_than_the_search_can_take(self) -> None:
        too_many = tuple((f"Course {index}", 2, 3) for index in range(make_task.most_courses() + 1))
        with mock.patch.object(make_task, "COURSES", too_many):
            with self.assertRaises(SystemExit):
                make_task.build_problem()

    def test_the_best_answer_fits_and_is_worth_the_best_value(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            (Path(temp) / "task.yaml").write_text(make_task.to_yaml(make_task.build_problem()), encoding="utf-8")
            result, _, _ = studio._compute_solve_bundle(temp)

        bits = result["solution"]["bitstring"]
        chosen = [course for bit, course in zip(bits, make_task.COURSES) if bit == "1"]
        hours = sum(hours for _name, hours, _value in chosen)
        value = sum(value for _name, _hours, value in chosen)
        self.assertLessEqual(hours, make_task.capacity())
        self.assertEqual(value, make_task.best_value())

    def test_the_script_prints_the_plan(self) -> None:
        completed = subprocess.run(
            [sys.executable, str(EXAMPLE / "show_plan.py")],
            capture_output=True,
            text=True,
            cwd=ROOT,
            check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        lines = completed.stdout.splitlines()
        for expected in ("Day 1 (8 h): Mathematics 6 h, Biology 2 h", "The solver found the best plan."):
            with self.subTest(line=expected):
                self.assertIn(expected, lines)


if __name__ == "__main__":
    unittest.main()
