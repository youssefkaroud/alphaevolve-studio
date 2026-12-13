"""Each solver method has the size limit that belongs to its method.

The search accepts up to ``MAX_VARIABLES`` variables, the exhaustive check
enumerates every assignment and stays at ``MAX_EXACT_VARIABLES``, and the p=1
simulator holds one amplitude per assignment and stays at ``MAX_QAOA_QUBITS``.
Nothing a search returns above the exhaustive limit is proven best, so the
readable report says so.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from studio_search.config import parse_studio_search  # noqa: E402
from studio_search.qubo import (  # noqa: E402
    MAX_EXACT_VARIABLES,
    MAX_GENETIC_WORK,
    MAX_QAOA_QUBITS,
    MAX_QAOA_WORK,
    MAX_VARIABLES,
    QUBOProblem,
    exact_solve,
    genetic_work,
    qaoa_work,
    solve_genetic,
    solve_qaoa,
)


def _mapping(count: int, *, pairs: bool = False) -> dict:
    variables = [f"x{index}" for index in range(count)]
    data: dict = {"variables": variables, "linear": dict.fromkeys(variables, 1.0)}
    if pairs:
        data["quadratic"] = [
            [variables[left], variables[right], -3.0]
            for left in range(count)
            for right in range(left + 1, count)
        ]
    return data


def _path(count: int) -> QUBOProblem:
    """Every variable is worth 1, and two neighbours cannot both be chosen.

    The best objective is ``(count + 1) // 2``: choose every other variable.
    """
    variables = [f"x{index}" for index in range(count)]
    return QUBOProblem.from_mapping(
        {
            "variables": variables,
            "linear": dict.fromkeys(variables, 1.0),
            "quadratic": [[variables[index], variables[index + 1], -3.0] for index in range(count - 1)],
        }
    )


class SearchSizeLimitTests(unittest.TestCase):
    def test_the_search_limit_is_five_thousand_and_above_the_exhaustive_limit(self) -> None:
        self.assertEqual(MAX_VARIABLES, 5000)
        self.assertGreater(MAX_VARIABLES, MAX_EXACT_VARIABLES)

    def test_the_search_accepts_a_problem_the_exhaustive_check_cannot_take(self) -> None:
        problem = QUBOProblem.from_mapping(_mapping(MAX_EXACT_VARIABLES + 1))
        self.assertEqual(len(problem.variables), MAX_EXACT_VARIABLES + 1)

    def test_the_search_accepts_the_largest_problem(self) -> None:
        problem = QUBOProblem.from_mapping(_mapping(MAX_VARIABLES))
        self.assertEqual(len(problem.variables), MAX_VARIABLES)

    def test_the_search_refuses_a_larger_problem(self) -> None:
        with self.assertRaisesRegex(ValueError, f"between 1 and {MAX_VARIABLES} variables"):
            QUBOProblem.from_mapping(_mapping(MAX_VARIABLES + 1))

    def test_the_exhaustive_check_still_refuses_more_than_twenty_variables(self) -> None:
        problem = QUBOProblem.from_mapping(_mapping(MAX_EXACT_VARIABLES + 1))
        with self.assertRaisesRegex(ValueError, f"at most {MAX_EXACT_VARIABLES} variables"):
            exact_solve(problem)

    def test_the_simulator_takes_twenty_variables(self) -> None:
        self.assertEqual(MAX_QAOA_QUBITS, 20)
        self.assertGreater(MAX_QAOA_QUBITS, 12)

    def test_the_simulator_still_refuses_more_than_its_limit(self) -> None:
        problem = QUBOProblem.from_mapping(_mapping(MAX_QAOA_QUBITS + 1))
        with self.assertRaisesRegex(ValueError, f"at most {MAX_QAOA_QUBITS} variables"):
            solve_qaoa(problem)

    def test_a_large_problem_is_searched_and_comes_back_unproven(self) -> None:
        problem = QUBOProblem.from_mapping(_mapping(MAX_VARIABLES))
        solution = solve_genetic(problem, seed=3, population_size=8, generations=4)
        self.assertEqual(len(solution.bitstring), MAX_VARIABLES)
        self.assertEqual(solution.objective, problem.score(solution.bitstring))
        self.assertGreater(solution.evaluations, 0)
        self.assertLessEqual(solution.evaluations, 8 * 4)
        self.assertIsNone(solution.exact_objective)
        self.assertEqual(solution.exact_bitstrings, ())

    def test_a_problem_above_the_exhaustive_limit_is_still_solved_to_its_best(self) -> None:
        solution = solve_genetic(_path(24), seed=0)
        self.assertEqual(solution.objective, 12.0)
        self.assertIsNone(solution.exact_objective)

    def test_a_large_pool_of_variables_is_solved_far_better_than_by_chance(self) -> None:
        # 500 variables is 25 times the exhaustive limit. A search that only
        # recombines random parents and scores each child once stays far below
        # 240 here (about 85 on a chain of 501); the local improvement of every
        # candidate is what carries the answer close to 250.
        problem = _path(500)
        solution = solve_genetic(problem, seed=0)
        self.assertEqual(solution.objective, problem.score(solution.bitstring))
        self.assertGreaterEqual(solution.objective, 240.0)
        self.assertLessEqual(solution.objective, 250.0)


class SearchStepLimitTests(unittest.TestCase):
    def test_steps_are_candidates_times_variables_and_pair_weights(self) -> None:
        problem = QUBOProblem.from_mapping(_mapping(10, pairs=True))
        self.assertEqual(genetic_work(problem, 96, 160), 96 * 160 * (10 + 45))

    def test_a_search_that_would_take_too_many_steps_is_refused(self) -> None:
        problem = QUBOProblem.from_mapping(_mapping(200, pairs=True))
        self.assertGreater(genetic_work(problem, 200, 200), MAX_GENETIC_WORK)
        with self.assertRaisesRegex(ValueError, f"{MAX_GENETIC_WORK:,} steps"):
            solve_genetic(problem, population_size=200, generations=200)

    def test_the_same_problem_is_searched_with_a_smaller_search(self) -> None:
        problem = QUBOProblem.from_mapping(_mapping(200, pairs=True))
        solution = solve_genetic(problem, seed=1, population_size=8, generations=4)
        self.assertGreater(solution.evaluations, 0)
        self.assertLessEqual(solution.evaluations, 8 * 4)
        self.assertEqual(solution.objective, problem.score(solution.bitstring))

    def test_the_largest_search_over_twenty_variables_is_unaffected(self) -> None:
        problem = QUBOProblem.from_mapping(_mapping(MAX_EXACT_VARIABLES, pairs=True))
        candidates = 1024 * 244
        self.assertLessEqual(candidates, 250_000)
        self.assertLess(genetic_work(problem, 1024, 244), MAX_GENETIC_WORK)

    def test_the_configuration_parser_refuses_a_search_that_would_take_too_many_steps(self) -> None:
        config = {
            "studio_search": {
                "solver": {
                    "method": "genetic",
                    "population_size": 200,
                    "generations": 200,
                    "problem": _mapping(200, pairs=True),
                }
            }
        }
        with self.assertRaisesRegex(ValueError, f"{MAX_GENETIC_WORK:,} steps"):
            parse_studio_search(config)

    def test_simulator_steps_are_distributions_times_assignments_and_variables(self) -> None:
        problem = QUBOProblem.from_mapping(_mapping(10))
        self.assertEqual(qaoa_work(problem, 8 * 8), 64 * 1024 * 10)

    def test_a_parameter_search_that_would_take_too_many_steps_is_refused(self) -> None:
        problem = QUBOProblem.from_mapping(_mapping(15))
        self.assertGreater(qaoa_work(problem, 32 * 32), MAX_QAOA_WORK)
        with self.assertRaisesRegex(ValueError, f"{MAX_QAOA_WORK:,} steps"):
            solve_qaoa(problem, grid_size=32)

    def test_the_largest_problem_is_searched_with_a_small_angle_grid(self) -> None:
        problem = QUBOProblem.from_mapping(_mapping(MAX_QAOA_QUBITS))
        self.assertLessEqual(qaoa_work(problem, 2 * 2), MAX_QAOA_WORK)
        self.assertGreater(qaoa_work(problem, 8 * 8), MAX_QAOA_WORK)

    def test_the_configuration_parser_refuses_a_parameter_search_that_would_take_too_many_steps(self) -> None:
        config = {"studio_search": {"solver": {"method": "qaoa", "grid_size": 32, "problem": _mapping(15)}}}
        with self.assertRaisesRegex(ValueError, f"{MAX_QAOA_WORK:,} steps"):
            parse_studio_search(config)

    def test_the_configuration_parser_accepts_a_problem_at_the_simulator_limit(self) -> None:
        config = {"studio_search": {"solver": {"method": "qaoa", "grid_size": 2, "problem": _mapping(MAX_QAOA_QUBITS)}}}
        search = parse_studio_search(config)
        assert search is not None and search.solver is not None
        self.assertEqual(len(search.solver.problem.variables), MAX_QAOA_QUBITS)

    def test_the_configuration_parser_accepts_a_problem_above_the_exhaustive_limit(self) -> None:
        config = {"studio_search": {"solver": {"method": "genetic", "problem": _mapping(MAX_EXACT_VARIABLES + 1)}}}
        search = parse_studio_search(config)
        assert search is not None and search.solver is not None
        self.assertEqual(len(search.solver.problem.variables), MAX_EXACT_VARIABLES + 1)


if __name__ == "__main__":
    unittest.main()
