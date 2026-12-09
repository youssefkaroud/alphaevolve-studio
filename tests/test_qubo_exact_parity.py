"""Parity guard for the exact QUBO solver.

``exact_solve`` was rewritten from a full re-evaluation per assignment to a
Gray-code walk that maintains a running objective. That is a ~5x speedup on the
hot path, and it is also exactly the kind of change that can silently return a
*wrong* optimum, so the exhaustive implementation is preserved here as an oracle
and compared case by case.

The oracle must stay a literal transcription of the original algorithm. Do not
"helpfully" optimise it -- its only job is to be obviously correct.
"""

from __future__ import annotations

import math
import random
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from studio_search.qubo import QUBOProblem, exact_solve  # noqa: E402


def reference_exact(problem: QUBOProblem, max_variables: int = 20):
    """The original exhaustive implementation, kept as an oracle."""
    if len(problem.variables) > max_variables:
        raise ValueError(f"exact QUBO solver supports at most {max_variables} variables")
    best_score = -math.inf
    best: list[str] = []
    n = len(problem.variables)
    assignment_count = 1 << n
    for index in range(assignment_count):
        bits = format(index, f"0{n}b")
        score = problem.score(bits)
        if score > best_score + 1e-12:
            best_score, best = score, [bits]
        elif math.isclose(score, best_score, rel_tol=0.0, abs_tol=1e-12):
            best.append(bits)
    return best_score, tuple(best), assignment_count


def _problem(variables: list[str], linear: dict[str, float], quadratic: list[list]) -> QUBOProblem:
    return QUBOProblem.from_mapping(
        {"variables": variables, "linear": linear, "quadratic": quadratic}
    )


class ExactSolveParityTests(unittest.TestCase):
    def assert_same_as_oracle(self, problem: QUBOProblem) -> None:
        fast = exact_solve(problem)
        oracle = reference_exact(problem)
        self.assertEqual(fast[2], oracle[2], "assignment count changed")
        self.assertAlmostEqual(fast[0], oracle[0], delta=1e-9, msg="optimal objective changed")
        self.assertEqual(
            set(fast[1]),
            set(oracle[1]),
            "the set of optimal assignments changed",
        )

    def test_single_variable(self) -> None:
        self.assert_same_as_oracle(_problem(["a"], {"a": -3.5}, []))

    def test_linear_only_maps_bits_to_the_right_variables(self) -> None:
        """MSB-first formatting means variable i lives at bit n-1-i."""
        variables = [f"x{i}" for i in range(6)]
        linear = {name: float(index + 1) for index, name in enumerate(variables)}
        self.assert_same_as_oracle(_problem(variables, linear, []))

    def test_every_assignment_ties(self) -> None:
        self.assert_same_as_oracle(_problem([f"x{i}" for i in range(5)], {}, []))

    def test_all_negative_favours_all_ones(self) -> None:
        variables = [f"x{i}" for i in range(5)]
        linear = {name: -1.0 for name in variables}
        quadratic = [["x0", "x1", -2.0], ["x2", "x3", -2.0]]
        self.assert_same_as_oracle(_problem(variables, linear, quadratic))

    def test_zero_weight_terms_and_mixed_signs(self) -> None:
        quadratic = [["a", "b", 1.0], ["b", "c", -2.0], ["a", "c", 0.0]]
        self.assert_same_as_oracle(
            _problem(["a", "b", "c"], {"a": 0.5, "b": -0.25, "c": 1.0}, quadratic)
        )

    def test_multiple_optimal_assignments_are_all_reported(self) -> None:
        variables = ["a", "b", "c", "d"]
        self.assert_same_as_oracle(
            _problem(variables, {"a": 1.0, "b": 1.0}, [["a", "b", -1.0], ["c", "d", -1.0]])
        )

    def test_random_dense_instances(self) -> None:
        rng = random.Random(2026)
        for trial in range(25):
            n = rng.randint(1, 13)
            variables = [f"x{i}" for i in range(n)]
            linear = {name: rng.uniform(-2.0, 2.0) for name in variables}
            quadratic = [
                [variables[i], variables[j], rng.uniform(-1.5, 1.5)]
                for i in range(n)
                for j in range(i + 1, n)
                if rng.random() < 0.55
            ]
            with self.subTest(trial=trial, n=n):
                self.assert_same_as_oracle(_problem(variables, linear, quadratic))

    def test_maximum_supported_size_matches_oracle(self) -> None:
        """n=16 is the size ``solve_hybrid`` uses, so it must be exact."""
        rng = random.Random(7)
        variables = [f"x{i}" for i in range(16)]
        linear = {name: rng.uniform(-1.0, 1.0) for name in variables}
        quadratic = [
            [variables[i], variables[j], rng.uniform(-1.0, 1.0)]
            for i in range(16)
            for j in range(i + 1, 16)
            if rng.random() < 0.4
        ]
        self.assert_same_as_oracle(_problem(variables, linear, quadratic))

    def test_rejects_too_many_variables(self) -> None:
        variables = [f"x{i}" for i in range(5)]
        with self.assertRaises(ValueError):
            exact_solve(_problem(variables, {}, []), max_variables=4)

    def test_rejects_bad_max_variables(self) -> None:
        problem = _problem(["a"], {"a": 1.0}, [])
        for bad in (0, -1, True):
            with self.subTest(max_variables=bad), self.assertRaises(ValueError):
                exact_solve(problem, max_variables=bad)  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main()
