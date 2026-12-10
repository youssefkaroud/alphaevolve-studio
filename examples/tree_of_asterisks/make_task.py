"""Write task.yaml: a yes/no problem whose best answer is a tree of asterisks.

Every cell of a small grid is one variable: is there an asterisk here?

* a cell that belongs to the tree is worth +1;
* any other cell costs 1;
* two neighbouring cells that are not both part of the tree cost another 1
  when both are filled.

The best answer is therefore the tree itself, and nothing else scores as high.

    python make_task.py        # rewrites task.yaml next to this file

Change HEIGHT or TRUNK and run it again to get a different tree.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

HEIGHT = 3  # rows of leaves
TRUNK = 1  # rows of trunk under them
WIDTH = 2 * HEIGHT - 1  # the widest row is the bottom row of leaves
SEED = 7


def tree_cells() -> set[tuple[int, int]]:
    """(row, column) of every asterisk in the tree; both count from 1."""
    cells = {
        (row, column)
        for row in range(1, HEIGHT + 1)
        for column in range(HEIGHT - row + 1, HEIGHT + row)
    }
    return cells | {(HEIGHT + extra, HEIGHT) for extra in range(1, TRUNK + 1)}


def build_problem() -> dict[str, Any]:
    """The problem as Studio reads it: names, one weight per cell, pair weights."""
    rows = HEIGHT + TRUNK
    names = {(row, column): f"r{row}c{column}" for row in range(1, rows + 1) for column in range(1, WIDTH + 1)}
    tree = tree_cells()
    linear = {name: (1 if cell in tree else -1) for cell, name in names.items()}
    quadratic = []
    for (row, column), name in names.items():
        for neighbour in ((row, column + 1), (row + 1, column)):
            other = names.get(neighbour)
            if other is None or ((row, column) in tree and neighbour in tree):
                continue
            quadratic.append([name, other, -1])
    return {
        "name": "tree_of_asterisks",
        "variables": list(names.values()),
        "linear": linear,
        "quadratic": quadratic,
    }


def to_yaml(problem: dict[str, Any]) -> str:
    """The problem as the text of a task.yaml file."""
    lines = [
        '# Written by make_task.py. Edit that script, not this file.',
        'name: "tree_of_asterisks"',
        "",
        "studio_search:",
        "  solver:",
        "    method: genetic",
        f"    seed: {SEED}",
        "    population_size: 96",
        "    generations: 160",
        "    problem:",
        f'      name: "{problem["name"]}"',
        "      variables: [" + ", ".join(problem["variables"]) + "]",
        "      linear:",
    ]
    lines += [f"        {name}: {weight}" for name, weight in problem["linear"].items()]
    lines.append("      quadratic:")
    lines += [f"        - [{left}, {right}, {weight}]" for left, right, weight in problem["quadratic"]]
    return "\n".join(lines) + "\n"


def main() -> None:
    target = Path(__file__).resolve().parent / "task.yaml"
    target.write_text(to_yaml(build_problem()), encoding="utf-8")
    print(f"wrote {target} ({len(tree_cells())} asterisks in the best answer)")


if __name__ == "__main__":
    main()
