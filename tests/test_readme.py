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
        quoted = {
            int(n)
            for n in re.findall(r"(\d+) stdin→stdout ops", _readme())
        }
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

    def test_execution_is_described_as_blocked_while_blocked(self) -> None:
        import evaluation_readiness

        if evaluation_readiness.current_readiness()["executionAllowed"]:
            self.skipTest("execution is allowed; the README's framing should change")
        self.assertIn("blocked", _readme().lower())

    def test_no_first_person_narration(self) -> None:
        prose = re.sub(r"```.*?```", "", _readme(), flags=re.S)
        for pattern in (r"\bI \b", r"\bmy \b", r"\bI've\b", r"\bmy\b"):
            with self.subTest(pattern=pattern):
                self.assertIsNone(re.search(pattern, prose))


if __name__ == "__main__":
    unittest.main()
