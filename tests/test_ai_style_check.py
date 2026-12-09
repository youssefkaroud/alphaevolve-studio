"""Tests for the AI-writing style linter.

The linter exists to keep the project's prose from reading as machine-generated.
That makes two failure modes equally bad:

* **Missing a tell.** A linter that scores everything as clean is decoration.
* **Flagging correct technical writing.** A linter that fires on the word
  "unlocked" in "no candidate execution was unlocked" trains maintainers to
  ignore it, which produces the first failure mode.

Both are tested here, using a deliberately bad control document and the real
repository text.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import tools.ai_style_check as chk  # noqa: E402

#: A passage built from every documented tell at once. If the linter cannot see
#: this, it is not working.
CONTROL = """# Our Platform

In recent years, our platform has become a pivotal part of the developer landscape,
showcasing a seamless and robust approach that leverages cutting-edge infrastructure.

It is important to note that this delivers comprehensive value. Moreover, the
architecture is not just fast, it's truly transformative. Additionally, we foster
innovation by underscoring the intricate interplay between teams, reflecting the
importance of collaboration.

Experts have noted that the system plays a significant role in driving outcomes.
It is a testament to our meticulous engineering, a tapestry of vibrant tooling.
Furthermore, researches suggest that adoption unlocks unprecedented potential.
"""


class ScanHelper(unittest.TestCase):
    def scan_text(self, text: str, name: str = "doc.md") -> chk.FileReport:
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / name
            path.write_text(text, encoding="utf-8")
            original = chk.ROOT
            chk.ROOT = Path(tmp)
            try:
                report = chk.scan(path)
            finally:
                chk.ROOT = original
        assert report is not None
        return report


class DetectionTests(ScanHelper):
    def test_control_document_scores_high(self) -> None:
        report = self.scan_text(CONTROL)
        self.assertGreater(report.per_1k, 300, "the linter cannot see a passage built from every tell")

    def test_control_hits_every_marker_family(self) -> None:
        kinds = {h.kind for h in self.scan_text(CONTROL).hits}
        for expected in ("lexical", "hedge", "transition", "weasel", "opener", "trailing-participle"):
            with self.subTest(kind=expected):
                self.assertIn(expected, kinds)

    def test_negative_parallelism_is_detected(self) -> None:
        report = self.scan_text("The design is not just fast, it's transformative.\n")
        self.assertIn("negative-parallelism", {h.kind for h in report.hits})

    def test_negative_parallelism_variants(self) -> None:
        for text in (
            "This is not only a parser but a contract.",
            "It's not about speed, it's about correctness.",
            "The change is less about tooling, more about discipline.",
        ):
            with self.subTest(text=text):
                report = self.scan_text(text + "\n")
                self.assertIn("negative-parallelism", {h.kind for h in report.hits})

    def test_trailing_participle_is_detected(self) -> None:
        report = self.scan_text("The team shipped the feature, reflecting the growing demand.\n")
        self.assertIn("trailing-participle", {h.kind for h in report.hits})

    def test_genuine_title_case_is_detected(self) -> None:
        report = self.scan_text("## Understanding The Core Design Principles\n\nProse.\n")
        self.assertIn("title-case-heading", {h.kind for h in report.hits})


class FalsePositiveTests(ScanHelper):
    def test_proper_noun_heading_is_not_title_case(self) -> None:
        report = self.scan_text("## Persistence: H2 and PostgreSQL / Supabase\n\nProse.\n")
        self.assertNotIn("title-case-heading", {h.kind for h in report.hits})

    def test_unlock_is_domain_vocabulary_here(self) -> None:
        """"No candidate execution was unlocked" is correct, not marketing."""
        report = self.scan_text("No candidate execution was unlocked by this change.\n")
        self.assertEqual(report.hits, [])

    def test_robust_scores_low_and_does_not_alone_fail(self) -> None:
        report = self.scan_text("A robust parser handles the malformed input.\n")
        self.assertLessEqual(report.score, 1)

    def test_fenced_code_is_not_scanned(self) -> None:
        report = self.scan_text("Intro.\n\n```python\nleverage = 'seamless tapestry'\n```\n")
        self.assertEqual(report.hits, [])

    def test_inline_code_is_not_scanned(self) -> None:
        report = self.scan_text("The `leverage_tapestry` flag is off.\n")
        self.assertEqual(report.hits, [])


class RepositoryTests(unittest.TestCase):
    """The real docs must stay clean. This is the regression gate."""

    def test_repository_prose_is_clean(self) -> None:
        reports = chk.collect()
        offenders = [(r.path, r.per_1k) for r in reports if r.score > 0]
        self.assertEqual(
            offenders,
            [],
            "AI-style markers appeared in project prose: "
            + ", ".join(f"{p} ({s}/1k)" for p, s in offenders),
        )

    def test_scan_covers_the_project(self) -> None:
        reports = chk.collect()
        paths = {r.path for r in reports}
        for expected in ("README.md", "CHANGELOG.md", "docs/project-review.md"):
            with self.subTest(path=expected):
                self.assertIn(expected, paths)
        self.assertGreater(sum(r.words for r in reports), 10_000)

    def test_vendored_and_third_party_text_is_skipped(self) -> None:
        paths = {r.path for r in chk.collect()}
        for skipped in ("THIRD_PARTY_NOTICES.md",):
            with self.subTest(path=skipped):
                self.assertNotIn(skipped, paths)

    def test_repository_prose_has_natural_cadence(self) -> None:
        """Burstiness below ~0.25 indicates even, machine-like pacing.

        This is a soft signal, but a large regression here is worth noticing.
        """
        for report in chk.collect():
            if report.words < 400:
                continue
            with self.subTest(path=report.path):
                self.assertGreater(
                    report.burstiness(),
                    0.25,
                    f"{report.path} has uniformly paced sentences ({report.burstiness()})",
                )


if __name__ == "__main__":
    unittest.main()
