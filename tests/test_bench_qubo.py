"""The benchmark helper must agree with the solver it measures.

A timing script that computes a different optimum from the shipped solver would
make every ratio it prints meaningless, so the two are compared here on small
instances where the naive scan is cheap.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

from bench_qubo import naive_solve, random_problem  # noqa: E402

from studio_search.qubo import exact_solve  # noqa: E402


class BenchQuboTests(unittest.TestCase):
    def test_random_problem_is_deterministic_for_a_seed(self) -> None:
        self.assertEqual(random_problem(8, 5), random_problem(8, 5))
        self.assertNotEqual(random_problem(8, 5), random_problem(8, 6))

    def test_naive_scan_matches_the_exact_solver(self) -> None:
        for seed in (1, 2, 3):
            with self.subTest(seed=seed):
                problem = random_problem(8, seed)
                exact = exact_solve(problem)
                naive = naive_solve(problem)
                self.assertAlmostEqual(exact[0], naive[0], places=9)
                self.assertEqual(set(exact[1]), set(naive[1]))
                self.assertEqual(exact[2], naive[2])


if __name__ == "__main__":
    unittest.main()
