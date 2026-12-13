"""Keep README.md truthful and its diagram renderable.

The README is the first thing a visitor reads and the easiest file in the
repository to let drift. Two failure modes are covered:

* **A broken diagram.** A Mermaid syntax error renders as an error box on
  GitHub. The structural checks here catch the mistakes that actually happen --
  an edge naming an undeclared node, or a ``:::class`` with no ``classDef``.
* **A false claim.** The README states the test count, the gate state, and the
  layout. Each of those is re-derived here from the code rather than trusted.

Nothing in this file renders Mermaid (that needs a browser); it checks the
document's internal consistency, which is where real breakage originates.
"""

from __future__ import annotations

import contextlib
import io
import os
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
README = ROOT / "README.md"


def _readme() -> str:
    return README.read_text(encoding="utf-8")


def _mermaid() -> str:
    match = re.search(r"```mermaid\n(.*?)```", _readme(), re.S)
    assert match is not None, "README has no mermaid diagram"
    return match.group(1)


class DiagramTests(unittest.TestCase):
    def test_has_a_mermaid_diagram(self) -> None:
        self.assertIn("```mermaid", _readme())

    def test_diagram_declares_a_flowchart(self) -> None:
        self.assertTrue(_mermaid().strip().startswith("flowchart"))

    def test_every_edge_references_a_declared_node(self) -> None:
        block = _mermaid()
        declared = {a or b for a, b in re.findall(r"^\s*([A-Z])\[|^\s*([A-Z])\{", block, re.M)}
        referenced = set(re.findall(r"([A-Z])\s*(?:-->|--|-.\.|\.->)", block))
        missing = sorted(referenced - declared)
        self.assertEqual(missing, [], f"edges name undeclared nodes: {missing}")

    def test_every_used_class_is_defined(self) -> None:
        block = _mermaid()
        used = set(re.findall(r":::\s*(\w+)", block))
        defined = set(re.findall(r"classDef\s+(\w+)", block))
        self.assertEqual(sorted(used - defined), [], "a :::class has no classDef")

    def test_diagram_names_only_real_modules(self) -> None:
        """Every studio_* component in the diagram must exist on disk."""
        block = _mermaid()
        named = set(re.findall(r"(studio_[a-z_]+)(?![a-z_.])", block))
        self.assertTrue(named, "the diagram names no modules")
        for module in sorted(named):
            with self.subTest(module=module):
                # Accept either a package directory or a module file.
                exists = (ROOT / module).is_dir() or (ROOT / f"{module}.py").is_file()
                self.assertTrue(
                    exists,
                    f"the diagram names {module}, which is neither a package nor a module",
                )


class ClaimTests(unittest.TestCase):
    def test_layout_block_lists_only_real_paths(self) -> None:
        block = re.search(r"## Repository layout\n\n```\n(.*?)```", _readme(), re.S)
        self.assertIsNotNone(block, "README has no layout block")
        for line in block.group(1).splitlines():
            entry = line.split()[0] if line.strip() else ""
            if not entry or "/" not in entry and "." not in entry:
                continue
            # Skip inline pairs such as "tasks/  templates/".
            for token in re.findall(r"[\w./-]+", line)[:1]:
                with self.subTest(entry=token):
                    self.assertTrue(
                        (ROOT / token.rstrip("/")).exists(),
                        f"layout block names {token}, which does not exist",
                    )

    def test_diagram_operation_count_matches_the_registry(self) -> None:
        """A count painted into the diagram is a claim like any other.

        ``aspects.describe`` was added after the bridge shipped, which left
        "17 stdin->stdout ops" in the diagram and the docs while the code
        registered 18. Derive the number from OPERATIONS so the diagram
        cannot silently disagree with the registry again.
        """
        import studio_api

        declared = len(studio_api.OPERATIONS)
        quoted = {int(n) for n in re.findall(r"(\d+) stdin→stdout ops", _readme())}
        if not quoted:
            self.skipTest("the diagram states no operation count")
        for number in sorted(quoted):
            with self.subTest(quoted=number):
                self.assertEqual(
                    number,
                    declared,
                    f"README claims {number} operations; the registry has {declared}",
                )

    def test_relative_links_resolve(self) -> None:
        broken = []
        for match in re.finditer(r"\]\(([^)#][^)]*)\)", _readme()):
            target = match.group(1).split("#")[0].strip()
            if not target or target.startswith(("http://", "https://", "mailto:")):
                continue
            if not (ROOT / target).exists():
                broken.append(target)
        self.assertEqual(broken, [], f"README links to missing paths: {broken}")

    def test_gate_states_match_the_code(self) -> None:
        """The gate table must agree with evaluation_readiness, not with memory."""
        import evaluation_readiness

        text = _readme()
        readiness = evaluation_readiness.current_readiness()
        states = {gate["id"]: gate["status"] for gate in readiness["gates"]}
        for gate_id, status in states.items():
            with self.subTest(gate=gate_id):
                self.assertIn(f"`{gate_id}`", text, f"README does not mention {gate_id}")
                self.assertIn(status, text, f"README does not show status {status} for {gate_id}")

    def test_execution_is_described_as_gated_on_every_check(self) -> None:
        """The README states the rule, not a verdict on the host that wrote it.

        ``executionAllowed`` is true only when all four checks pass, so a README
        that called execution open, or called it stopped, would be wrong on some
        host. The rule is right on every host.
        """
        text = _readme()
        self.assertIn("`executionAllowed` turns `true` when all four checks", text)
        self.assertIn("It fails closed", text)
        self.assertNotIn("Candidate execution is blocked", text)

    def test_no_first_person_narration(self) -> None:
        prose = re.sub(r"```.*?```", "", _readme(), flags=re.S)
        for pattern in (r"\bI \b", r"\bmy \b", r"\bI've\b", r"\bmy\b"):
            with self.subTest(pattern=pattern):
                self.assertIsNone(re.search(pattern, prose))

    def test_diagram_parity_label_matches_scorer_coverage(self) -> None:
        """The "3/3 parity" label is a claim about migrated tasks, so derive it."""
        import evaluation_readiness

        coverage = evaluation_readiness.trusted_scoring_coverage()
        expected = (len(coverage["migrated"]), len(coverage["migrated"]) + len(coverage["legacy"]))
        quoted = {(int(a), int(b)) for a, b in re.findall(r"(\d+)/(\d+) parity", _readme())}
        self.assertTrue(quoted, "the diagram states no parity label")
        for pair in sorted(quoted):
            with self.subTest(quoted=pair):
                self.assertEqual(
                    pair,
                    expected,
                    f"README claims {pair[0]}/{pair[1]} parity; coverage is {expected[0]}/{expected[1]}",
                )
        table = {(int(a), int(b)) for a, b in re.findall(r"(\d+)/(\d+) tasks score on the host", _readme())}
        for pair in sorted(table):
            with self.subTest(table=pair):
                self.assertEqual(pair, expected, "the gate table's task count disagrees with coverage")

    def test_diagram_containment_label_matches_the_evidence(self) -> None:
        """The "14/14 contained" label must match the recorded adversarial matrix."""
        import json

        import evaluation_readiness

        path = Path(os.environ.get(evaluation_readiness.EVIDENCE_ENV) or evaluation_readiness.DEFAULT_EVIDENCE_PATH)
        if not path.is_absolute():
            path = ROOT / path
        evidence = json.loads(path.read_text(encoding="utf-8"))
        self.assertTrue(evidence.get("safe"), "the evidence file does not record a contained matrix")
        expected = (int(evidence["passed"]), int(evidence["total"]))
        quoted = {(int(a), int(b)) for a, b in re.findall(r"(\d+)/(\d+) contained", _readme())}
        self.assertTrue(quoted, "the diagram states no containment label")
        for pair in sorted(quoted):
            with self.subTest(quoted=pair):
                self.assertEqual(
                    pair,
                    expected,
                    f"README claims {pair[0]}/{pair[1]} contained; the evidence records {expected[0]}/{expected[1]}",
                )
        row = next((line for line in _readme().splitlines() if "`isolation-integration`" in line), "")
        self.assertTrue(row, "README has no isolation-integration row")
        match = re.search(r"contain all (\d+) adversarial cases", row)
        self.assertIsNotNone(match, "the isolation row does not state a case count")
        self.assertEqual(
            int(match.group(1)),
            expected[1],
            "the isolation row's case count disagrees with the evidence",
        )
        backend = ((evidence.get("backend") or {}).get("probe") or {}).get("name")
        self.assertIn(
            str(backend).lower(),
            row.lower(),
            "the isolation row does not name the backend the evidence records",
        )

    def test_readme_identifiers_exist_in_the_code(self) -> None:
        """A backticked camelCase identifier in the README must exist in the code.

        ``evaluationAllowed`` was published in the README while the gate reports
        ``executionAllowed``. No test read the prose identifiers, so nothing
        caught it.
        """
        tokens = sorted(set(re.findall(r"`([a-z][a-z0-9]*(?:[A-Z][A-Za-z0-9]*)+)`", _readme())))
        self.assertTrue(tokens, "README has no camelCase identifiers to check")
        suffixes = {".py", ".java", ".yaml", ".yml", ".sql", ".js", ".html"}
        skipped = {".venv", ".git", "build", "vendor", "node_modules", "__pycache__"}
        chunks: list[str] = []
        for directory, subdirs, files in os.walk(ROOT):
            subdirs[:] = [name for name in subdirs if name not in skipped]
            for name in files:
                if Path(name).suffix in suffixes:
                    chunks.append((Path(directory) / name).read_text(encoding="utf-8", errors="ignore"))
        corpus = "\n".join(chunks)
        for token in tokens:
            with self.subTest(token=token):
                self.assertIn(token, corpus, f"README names {token}, which no source file contains")

    def test_the_console_sample_is_the_solver_output(self) -> None:
        """The sample under "Try it" is checked against a live solve, line by line."""
        import studio

        block = re.search(r"```console\n(.*?)```", _readme(), re.S)
        self.assertIsNotNone(block, "README has no console sample")
        shown = [line for line in block.group(1).splitlines()[1:] if line != "…"]
        self.assertTrue(shown, "the console sample shows no output")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = studio._solve_task(str(ROOT / "tasks" / "interval_scheduling_qaoa"), as_json=False)
        self.assertEqual(code, 0)
        printed = out.getvalue().splitlines()
        self.assertEqual(printed[: len(shown)], shown)

    def test_supported_python_floor_is_consistent(self) -> None:
        """The advertised floor is the one the CLI enforces, and the retired one is gone."""
        import studio

        major, minor = studio.MIN_PYTHON
        self.assertEqual((major, minor), (3, 11), "the floor changed; update the badge and this pin")
        self.assertIn(f"python-{major}.{minor}%2B", _readme())
        retired = re.compile(r"(?<![\d.])3\.10(?![\d])")
        files = [
            README,
            ROOT / "CONTRIBUTING.md",
            ROOT / "SUPPORT.md",
            ROOT / "studio.py",
            ROOT / "studio_council" / "context.py",
            *sorted((ROOT / "docs").glob("*.md")),
        ]
        for path in files:
            with self.subTest(path=path.name):
                self.assertIsNone(
                    retired.search(path.read_text(encoding="utf-8")),
                    f"{path.name} still names the retired interpreter",
                )


if __name__ == "__main__":
    unittest.main()
