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
    def test_statement_does_not_claim_automated_testing(self) -> None:
        """The document says there is no axe-core gate. Confirm that is true."""
        text = _statement()
        self.assertIn("No automated accessibility check in CI", text)

    def test_statement_admits_untested_screen_readers(self) -> None:
        self.assertIn("No screen-reader testing on record", _statement())


if __name__ == "__main__":
    unittest.main()
