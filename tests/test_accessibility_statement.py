"""Keep ACCESSIBILITY.md honest.

The statement makes measurable claims about the terminal dashboard and the web
workbench. Documentation that describes accessibility features the code does not
have is worse than no statement at all: it tells a user who depends on a feature
that they are supported when they are not.

Each test below re-measures the property the document claims and compares. When
the markup changes, the document and the test must change together.
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATEMENT = ROOT / "ACCESSIBILITY.md"
INDEX = ROOT / "local_studio" / "web" / "index.html"
CSS_DIR = ROOT / "local_studio" / "web" / "assets"
TERMINAL = ROOT / "studio.py"


def _statement() -> str:
    return STATEMENT.read_text(encoding="utf-8")


def _html() -> str:
    return INDEX.read_text(encoding="utf-8")


def _css() -> str:
    return "\n".join(p.read_text(encoding="utf-8") for p in CSS_DIR.glob("*.css"))


class StatementExistsTests(unittest.TestCase):
    def test_statement_exists_and_is_linked(self) -> None:
        self.assertTrue(STATEMENT.is_file())
        for linkable in ("README.md", "CONTRIBUTING.md"):
            with self.subTest(file=linkable):
                text = (ROOT / linkable).read_text(encoding="utf-8")
                self.assertIn("ACCESSIBILITY.md", text)

    def test_statement_lists_known_limitations(self) -> None:
        """A statement with no limitations is marketing, not accessibility."""
        self.assertIn("## Known limitations", _statement())


class TerminalClaimTests(unittest.TestCase):
    def test_no_ansi_escapes_in_the_dashboard(self) -> None:
        """The statement claims zero escape sequences; verify it."""
        source = TERMINAL.read_text(encoding="utf-8")
        escapes = len(re.findall(r"\033\[|\x1b\[", source))
        self.assertEqual(
            escapes,
            0,
            "the dashboard now emits ANSI escapes, so the accessibility statement "
            "is wrong and NO_COLOR support may be needed",
        )

    def test_statement_does_not_claim_no_color_support(self) -> None:
        """NO_COLOR is meaningless without colour; do not promise it."""
        text = _statement()
        self.assertNotIn(
            "NO_COLOR=1",
            text,
            "the statement instructs users to set NO_COLOR, but the dashboard emits no colour",
        )


class WebClaimTests(unittest.TestCase):
    def test_no_external_assets(self) -> None:
        external = re.findall(r'(?:src|href)="https?://', _html())
        self.assertEqual(external, [], "external assets break the offline and CSP guarantees")

    def test_live_regions_exist(self) -> None:
        html = _html()
        self.assertGreater(html.count("aria-live") + html.count('role="status"'), 0)

    def test_labels_present_for_form_controls(self) -> None:
        self.assertGreater(_html().count("<label"), 0)

    def test_document_language_is_declared(self) -> None:
        self.assertIsNotNone(re.search(r"<html[^>]*\slang=", _html()))

    def test_claimed_absences_are_still_absent(self) -> None:
        """The statement says tables, fieldset, and prefers-color-scheme are absent.

        If any is added, the limitation entries become false and must be updated.
        """
        html, css = _html(), _css()
        self.assertEqual(html.count("<table"), 0, "tables were added; update the limitations")
        self.assertEqual(html.count("<fieldset"), 0, "fieldset grouping was added; update the limitations")
        self.assertEqual(
            css.count("prefers-color-scheme"), 0, "colour-scheme support was added; update the statement"
        )

    def test_reduced_motion_is_honoured(self) -> None:
        self.assertGreater(_css().count("prefers-reduced-motion"), 0)


class HonestyTests(unittest.TestCase):
    def test_statement_describes_the_automated_gate_that_exists(self) -> None:
        """The document must describe the gate as it is, and the gate must exist."""
        text = _statement()
        self.assertIn("axe-core", text)
        self.assertNotIn("No automated accessibility check in CI", text)
        workflow = ROOT / ".github" / "workflows" / "accessibility.yml"
        self.assertTrue(workflow.is_file(), "the statement names a workflow that does not exist")
        self.assertIn("axe-core", workflow.read_text(encoding="utf-8"))

    def test_statement_admits_untested_screen_readers(self) -> None:
        self.assertIn("No screen-reader testing on record", _statement())


class IssueTemplateTests(unittest.TestCase):
    """All issue templates use GitHub's structured form, and stay valid.

    The accessibility template was originally a Markdown file with YAML front
    matter while the other two were ``.yml`` forms. Both kinds render in the
    chooser, so nothing was broken, but the freeform one accepted a report with
    no assistive-technology field, which is the one field a barrier report needs
    to be actionable. A malformed form is worse than a Markdown one: GitHub
    drops it from the chooser rather than showing an error.
    """

    TEMPLATES = ROOT / ".github" / "ISSUE_TEMPLATE"

    def _forms(self) -> dict[str, dict]:
        import yaml

        forms = {}
        for path in sorted(self.TEMPLATES.glob("*.yml")):
            forms[path.name] = yaml.safe_load(path.read_text(encoding="utf-8"))
        return forms

    def test_no_freeform_markdown_templates_remain(self) -> None:
        leftovers = sorted(p.name for p in self.TEMPLATES.glob("*.md"))
        self.assertEqual(
            leftovers,
            [],
            f"these templates fall back to freeform entry: {leftovers}",
        )

    def test_every_form_declares_the_required_keys(self) -> None:
        forms = self._forms()
        self.assertTrue(forms, "no issue forms found")
        for name, body in forms.items():
            with self.subTest(template=name):
                for key in ("name", "description", "body"):
                    self.assertIn(key, body, f"{name} is missing {key}")
                self.assertIsInstance(body["body"], list)
                self.assertTrue(body["body"], f"{name} has an empty body")

    def test_every_body_entry_has_a_known_type(self) -> None:
        known = {"markdown", "textarea", "input", "checkboxes", "dropdown"}
        for name, body in self._forms().items():
            for index, entry in enumerate(body["body"]):
                with self.subTest(template=name, index=index):
                    self.assertIn(entry.get("type"), known)

    def test_body_ids_are_unique_and_required_fields_have_them(self) -> None:
        for name, body in self._forms().items():
            ids = [e.get("id") for e in body["body"] if e.get("id")]
            with self.subTest(template=name):
                self.assertEqual(len(ids), len(set(ids)), f"{name} repeats an id")
            for entry in body["body"]:
                if entry.get("type") == "markdown":
                    continue
                with self.subTest(template=name, entry=entry.get("id")):
                    self.assertIsNotNone(
                        entry.get("id"), f"{name} has a field with no id"
                    )
                    if entry.get("validations", {}).get("required"):
                        self.assertIn("label", entry.get("attributes", {}))

    def test_accessibility_form_captures_assistive_technology(self) -> None:
        """A barrier report is not actionable without knowing the AT in use."""
        body = self._forms()["accessibility.yml"]
        ids = {e.get("id") for e in body["body"]}
        self.assertIn("assistive_tech", ids)
        entry = next(e for e in body["body"] if e.get("id") == "assistive_tech")
        self.assertTrue(
            entry.get("validations", {}).get("required"),
            "assistive technology must be required, not optional",
        )


if __name__ == "__main__":
    unittest.main()
