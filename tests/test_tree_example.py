"""The tree example solves to a tree, and its files stay in step."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "tree_of_asterisks"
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


class TreeExampleTests(unittest.TestCase):
    def test_the_committed_task_is_what_the_generator_writes(self) -> None:
        self.assertEqual(
            (EXAMPLE / "task.yaml").read_text(encoding="utf-8"),
            make_task.to_yaml(make_task.build_problem()),
        )

    def test_the_best_answer_is_the_tree(self) -> None:
        rows = make_task.HEIGHT + make_task.TRUNK
        expected = "".join(
            "1" if (row, column) in make_task.tree_cells() else "0"
            for row in range(1, rows + 1)
            for column in range(1, make_task.WIDTH + 1)
        )
        with tempfile.TemporaryDirectory() as temp:
            (Path(temp) / "task.yaml").write_text(make_task.to_yaml(make_task.build_problem()), encoding="utf-8")
            result, _, _ = studio._compute_solve_bundle(temp)

        solution = result["solution"]
        self.assertEqual(solution["bitstring"], expected)
        self.assertEqual(solution["objective"], len(make_task.tree_cells()))

    def test_the_script_prints_the_tree(self) -> None:
        completed = subprocess.run(
            [sys.executable, str(EXAMPLE / "show_tree.py")],
            capture_output=True,
            text=True,
            cwd=ROOT,
            check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        lines = completed.stdout.splitlines()
        for row in ("  *", " ***", "*****"):
            with self.subTest(row=row):
                self.assertIn(row, lines)
        self.assertIn("The solver found the best tree.", lines)


if __name__ == "__main__":
    unittest.main()
