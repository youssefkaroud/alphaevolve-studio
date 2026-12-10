"""Solve the tree task with Studio's local solver and print the answer.

    python show_tree.py

It runs the command you would type yourself,

    python studio.py solve examples/tree_of_asterisks --json

and draws the solver's answer as a tree. Nothing leaves the machine: the
solver is a small classical search that lives in this repository.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from make_task import WIDTH, tree_cells

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


def main() -> int:
    print("$ python studio.py solve examples/tree_of_asterisks --json")
    completed = subprocess.run(
        [sys.executable, str(ROOT / "studio.py"), "solve", str(HERE), "--json"],
        capture_output=True,
        text=True,
        cwd=ROOT,
        check=False,
    )
    if completed.returncode != 0:
        sys.stderr.write(completed.stdout + completed.stderr)
        return completed.returncode

    solution = json.loads(completed.stdout)["solution"]
    bits = solution["bitstring"]
    print()
    for start in range(0, len(bits), WIDTH):
        print("".join("*" if bit == "1" else " " for bit in bits[start : start + WIDTH]).rstrip())
    print()

    best = len(tree_cells())
    found = bits.count("1")
    print(f"{found} asterisks; the solver scored {solution['objective']:.0f} and the best possible is {best}.")
    if found != best:
        print("The solver stopped short of the best tree. Try another seed in make_task.py.")
        return 1
    print("The solver found the best tree.")
    return 0


if __name__ == "__main__":
    main()
