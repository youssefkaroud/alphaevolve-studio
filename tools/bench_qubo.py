#!/usr/bin/env python3
"""Rerunnable timing for the exact QUBO solver.

The changelog records a 5.5x speedup at 20 variables for the Gray-code walk
against the implementation it replaced. That implementation is no longer in the
tree, so this script cannot reproduce the ratio. It reports what can be rerun:

* absolute throughput of the shipped ``exact_solve`` on seeded random
  instances, and
* the same optimum from a naive scan that rescores every assignment from
  scratch, with the ratio between the two.

The naive ratio is not the historical 5.5x. It compares the walk with a scan
written in this file, not with the code that was replaced.

Nothing here calls a model, a provider, or a network service.
"""

from __future__ import annotations

import argparse
import random
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from studio_search.qubo import MAX_EXACT_VARIABLES, QUBOProblem, exact_solve  # noqa: E402


def random_problem(n: int, seed: int, density: float = 0.5) -> QUBOProblem:
    """Build a seeded random maximization instance with ``n`` binary variables."""
    rng = random.Random(seed)
    variables = tuple(f"x{index:02d}" for index in range(n))
    linear = tuple(float(rng.randint(-9, 9)) for _ in range(n))
    quadratic = tuple(
        (left, right, float(rng.randint(-9, 9)))
        for left in range(n)
        for right in range(left + 1, n)
        if rng.random() < density
    )
    return QUBOProblem(
        name=f"bench-n{n}-seed{seed}",
        variables=variables,
        linear=linear,
        quadratic=quadratic,
    )


def naive_solve(problem: QUBOProblem) -> tuple[float, tuple[str, ...], int]:
    """Enumerate every assignment and rescore it from scratch.

    Returns the best objective, every assignment tied for it within the same
    1e-12 tolerance the shipped solver uses, and the number of evaluations.
    The tie set is compared as a set, because the two scans enumerate in
    different orders.
    """
    n = len(problem.variables)
    best = float("-inf")
    best_assignments: list[str] = []
    evaluations = 0
    for mask in range(1 << n):
        bits = format(mask, f"0{n}b")
        score = problem.score(bits)
        evaluations += 1
        if score > best + 1e-12:
            best = score
            best_assignments = [bits]
        elif abs(score - best) <= 1e-12:
            best_assignments.append(bits)
    return best, tuple(best_assignments), evaluations


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Time the exact QUBO solver on seeded random instances.",
    )
    parser.add_argument("--sizes", type=int, nargs="+", default=[12, 16, 20])
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--density", type=float, default=0.5)
    parser.add_argument(
        "--naive-max",
        type=int,
        default=16,
        help="largest size for which the naive comparison runs",
    )
    args = parser.parse_args(argv)
    for size in args.sizes:
        if not 1 <= size <= MAX_EXACT_VARIABLES:
            parser.error(f"sizes must be between 1 and {MAX_EXACT_VARIABLES}")

    print(f"{'n':>4} {'exact s':>9} {'assign/s':>12} {'naive s':>9} {'ratio':>7}")
    for size in args.sizes:
        problem = random_problem(size, args.seed, args.density)
        started = time.perf_counter()
        objective, selected, evaluations = exact_solve(problem)
        elapsed = time.perf_counter() - started
        line = f"{size:>4} {elapsed:>9.3f} {evaluations / elapsed:>12,.0f}"
        if size <= args.naive_max:
            started = time.perf_counter()
            naive_objective, naive_assignments, _ = naive_solve(problem)
            naive_elapsed = time.perf_counter() - started
            if abs(naive_objective - objective) > 1e-9 or set(naive_assignments) != set(selected):
                print(
                    f"     MISMATCH exact={objective} {sorted(selected)} "
                    f"naive={naive_objective} {sorted(naive_assignments)}"
                )
                return 1
            line += f" {naive_elapsed:>9.3f} {naive_elapsed / elapsed:>7.1f}x"
        else:
            line += f" {'-':>9} {'-':>7}"
        print(line)
    print()
    print("The ratio compares the shipped Gray-code walk with the naive scan in this")
    print("file. It is not the historical 5.5x figure, which compared the walk with")
    print("the implementation it replaced; that code is no longer in the tree.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
