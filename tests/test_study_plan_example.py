"""The study-plan example finds the best plan, and its files stay in step."""

from __future__ import annotations

import importlib.util
import re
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
        # More than one plan is worth the best value, so the test reads back
        # the plan the solver printed instead of pinning one of them.
        day_lines = [line for line in lines if line.startswith("Day ")]
        self.assertEqual(len(day_lines), make_task.DAYS)
        shares: dict[str, int] = {}
        for line in day_lines:
            match = re.fullmatch(r"Day (\d+) \((\d+) h\): (.+)", line)
            self.assertIsNotNone(match, line)
            assert match is not None
            items = [(name.strip(), hours) for name, hours in re.findall(r"([A-Za-z ]+?) (\d+) h", match.group(3))]
            self.assertEqual(int(match.group(2)), sum(int(hours) for _name, hours in items), line)
            for name, hours in items:
                shares[name] = shares.get(name, 0) + int(hours)
        courses = {name: (hours, value) for name, hours, value in make_task.COURSES}
        self.assertLessEqual(set(shares), set(courses))
        self.assertEqual(shares, {name: courses[name][0] for name in shares})
        self.assertEqual(sum(shares.values()), make_task.capacity())
        self.assertEqual(sum(courses[name][1] for name in shares), make_task.best_value())
        self.assertIn("The solver found the best plan.", lines)


if __name__ == "__main__":
    unittest.main()
