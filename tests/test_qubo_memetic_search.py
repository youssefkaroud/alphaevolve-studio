"""The default search improves every candidate and closes with exact block moves.

The search itself is pinned in ``test_qubo_size_limits.py`` and
``test_studio_search_integration.py``. This file pins the two parts that make
it more than a plain genetic algorithm: the descent that turns a crossover
child into a local optimum, and the block enumeration that escapes the local
optima no single flip can leave.
"""

from __future__ import annotations

import random
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from studio_search.qubo import QUBOProblem, _improve_block, solve_genetic  # noqa: E402


def _path(count: int) -> QUBOProblem:
    """Every variable is worth 1, and two neighbours cannot both be chosen."""
    variables = [f"x{index}" for index in range(count)]
    return QUBOProblem.from_mapping(
        {
            "variables": variables,
            "linear": dict.fromkeys(variables, 1.0),
            "quadratic": [[variables[index], variables[index + 1], -3.0] for index in range(count - 1)],
        }
    )


def _sparse(count: int, pairs: int, seed: int) -> QUBOProblem:
    rng = random.Random(seed)
    variables = [f"x{index}" for index in range(count)]
    edges: set[tuple[int, int]] = set()
    while len(edges) < pairs:
        left, right = rng.randrange(count), rng.randrange(count)
        if left != right:
            edges.add((min(left, right), max(left, right)))
    return QUBOProblem(
        name=f"sparse-{count}-{seed}",
        variables=tuple(variables),
        linear=tuple(rng.uniform(-1.0, 1.0) for _ in range(count)),
        quadratic=tuple((left, right, rng.uniform(-1.0, 1.0)) for left, right in sorted(edges)),
    )


def _neighbours(problem: QUBOProblem) -> list[list[tuple[int, float]]]:
    neighbours: list[list[tuple[int, float]]] = [[] for _ in problem.variables]
    for left, right, weight in problem.quadratic:
        neighbours[left].append((right, weight))
        neighbours[right].append((left, weight))
    return neighbours


def _field(problem: QUBOProblem, bits: list[int], neighbours: list[list[tuple[int, float]]]) -> list[float]:
    """The field the search maintains: a variable's own weight plus its set neighbours."""
    field = list(problem.linear)
    for index, value in enumerate(bits):
        if value:
            for other, weight in neighbours[index]:
                field[other] += weight
    return field


def _bitstring(bits: list[int]) -> str:
    return "".join("1" if bit else "0" for bit in bits)


class BlockImprovementTests(unittest.TestCase):
    def test_a_block_with_two_defects_is_re_solved_to_its_best(self) -> None:
        problem = _path(14)
        neighbours = _neighbours(problem)
        # Two places where a variable and its neighbour are both left out. No
        # single flip improves this assignment; flipping the stretch between
        # the two defects does, and only an enumeration finds that.
        bits = [1, 0, 1, 0, 0, 1, 0, 1, 0, 0, 1, 0, 1, 0]
        objective = problem.score(_bitstring(bits))
        self.assertEqual(objective, 6.0)
        for index in range(len(bits)):
            flipped = bits[:]
            flipped[index] ^= 1
            self.assertLessEqual(problem.score(_bitstring(flipped)), objective, index)

        field = _field(problem, bits, neighbours)
        improved, spent, moved = _improve_block(bits, field, objective, 5, neighbours, 10**9, 12, 1e-9)
        self.assertEqual(sorted(moved), [4, 5, 6, 7, 8])
        self.assertEqual(improved, 7.0)
        self.assertEqual(bits, [1, 0, 1, 0, 1, 0, 1, 0, 1, 0, 1, 0, 1, 0])
        self.assertEqual(problem.score(_bitstring(bits)), improved)
        self.assertEqual(_field(problem, bits, neighbours), field)
        self.assertLessEqual(spent, 12 * 13 + (1 << 12) * 3)

    def test_a_block_that_is_already_optimal_is_left_alone(self) -> None:
        problem = _path(14)
        neighbours = _neighbours(problem)
        bits = [1, 0] * 7
        objective = problem.score(_bitstring(bits))
        field = _field(problem, bits, neighbours)
        improved, _spent, moved = _improve_block(bits, field, objective, 6, neighbours, 10**9, 12, 1e-9)
        self.assertEqual(moved, [])
        self.assertEqual(improved, objective)
        self.assertEqual(bits, [1, 0] * 7)

    def test_a_block_that_does_not_fit_in_the_steps_is_left_alone(self) -> None:
        problem = _path(14)
        neighbours = _neighbours(problem)
        bits = [1, 0, 1, 0, 0, 1, 0, 1, 0, 0, 1, 0, 1, 0]
        objective = problem.score(_bitstring(bits))
        field = _field(problem, bits, neighbours)
        improved, spent, moved = _improve_block(bits, field, objective, 5, neighbours, 100, 12, 1e-9)
        self.assertEqual(moved, [])
        self.assertEqual(improved, objective)
        self.assertEqual(bits, [1, 0, 1, 0, 0, 1, 0, 1, 0, 0, 1, 0, 1, 0])
        self.assertLessEqual(spent, 100)
        self.assertGreater(spent, 80)

    def test_a_small_component_is_re_solved_whole(self) -> None:
        problem = _path(6)
        neighbours = _neighbours(problem)
        # A local optimum that is not the best: two of the six variables are
        # set, and no single flip helps. The block is the whole component, so
        # the enumeration returns the best assignment outright.
        bits = [0, 1, 0, 0, 1, 0]
        objective = problem.score(_bitstring(bits))
        self.assertEqual(objective, 2.0)
        for index in range(len(bits)):
            single = bits[:]
            single[index] ^= 1
            self.assertLessEqual(problem.score(_bitstring(single)), objective, index)
        field = _field(problem, bits, neighbours)
        improved, spent, moved = _improve_block(bits, field, objective, 0, neighbours, 10**9, 12, 1e-9)
        self.assertEqual(improved, 3.0)
        self.assertEqual(problem.score(_bitstring(bits)), improved)
        self.assertEqual(sorted(moved), [0, 1, 2])
        self.assertEqual(_field(problem, bits, neighbours), field)
        self.assertLessEqual(spent, 6 * 3 + (1 << 6) * 3)


class MemeticSearchTests(unittest.TestCase):
    def test_the_search_reaches_the_exhaustive_optimum_on_small_problems(self) -> None:
        for problem_seed in range(6):
            problem = _sparse(16, 32, problem_seed)
            for search_seed in range(3):
                with self.subTest(problem=problem_seed, seed=search_seed):
                    solution = solve_genetic(problem, seed=search_seed)
                    # The two sums round differently, so compare them as floats.
                    self.assertAlmostEqual(solution.objective, solution.exact_objective, places=9)
                    self.assertEqual(solution.objective, problem.score(solution.bitstring))

    def test_the_answer_is_a_local_optimum(self) -> None:
        # Every candidate is descended until no single flip improves it, and a
        # search this small gets no block-improvement reserve, so the best
        # candidate the search kept cannot be improved by one flip.
        problem = _sparse(60, 120, 11)
        for seed in range(3):
            with self.subTest(seed=seed):
                solution = solve_genetic(problem, seed=seed, population_size=24, generations=12)
                self.assertEqual(solution.objective, problem.score(solution.bitstring))
                self.assertLessEqual(solution.evaluations, 24 * 12)
                bits = [bit == "1" for bit in solution.bitstring]
                for index in range(len(bits)):
                    flipped = bits[:]
                    flipped[index] = not flipped[index]
                    self.assertLessEqual(
                        problem.score("".join("1" if bit else "0" for bit in flipped)),
                        solution.objective,
                        index,
                    )


if __name__ == "__main__":
    unittest.main()
