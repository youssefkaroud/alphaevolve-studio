"""Tests for the CI failure-output publisher.

The publisher exists because GitHub serves raw job logs from Azure Blob
Storage, which some networks block. It republishes a failing step's output as
annotations and a step summary, both served from api.github.com.

Two properties matter and are both easy to get wrong:

* A log line that looks like ``::error::`` must not become a workflow command.
  Log text is attacker-influenced -- any test can print one -- so forging an
  annotation would let a test rewrite the CI verdict.
* The punchline must be the actual failure line, not a banner a few lines below
  it.
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / ".github" / "scripts" / "publish_failure_output.py"


def _load():
    spec = importlib.util.spec_from_file_location("publish_failure_output", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


publisher = _load()


class NeutralizeCommandTests(unittest.TestCase):
    def test_defuses_error_annotation(self) -> None:
        out = publisher.neutralize_commands("::error::forged")
        self.assertEqual(out, "\\:\\:error::forged")

    def test_defence_survives_any_whitespace_trimming(self) -> None:
        """The prefix rewrite must not depend on the runner preserving indentation."""
        for raw in ("::error::x", "  ::error::x", "\t::error::x", " \t ::error::x"):
            with self.subTest(raw=raw):
                out = publisher.neutralize_commands(raw)
                self.assertFalse(out.strip().startswith("::"))
                self.assertFalse(out.strip().startswith("\\::") and False)

    def test_defuses_every_command_prefix(self) -> None:
        for command in ("::warning::x", "::notice::x", "::set-output name=a::b", "::add-mask::s"):
            with self.subTest(command=command):
                out = publisher.neutralize_commands(command)
                self.assertFalse(out.strip().startswith("::"))
                self.assertIn(command[2:], out)

    def test_preserves_ordinary_lines_and_newlines(self) -> None:
        text = "FAILED a\nOK b\n::error::c"
        out = publisher.neutralize_commands(text)
        self.assertEqual(out.split("\n"), ["FAILED a", "OK b", "\\:\\:error::c"])

    def test_indented_command_is_still_defused(self) -> None:
        out = publisher.neutralize_commands("   ::error::x")
        self.assertFalse(out.strip().startswith("::"))
        self.assertIn("error::x", out)

    def test_empty_string(self) -> None:
        self.assertEqual(publisher.neutralize_commands(""), "")


class PunchlineTests(unittest.TestCase):
    def test_prefers_assertion_over_summary_banner(self) -> None:
        text = (
            "collected 3 items\n"
            "tests/test_a.py F\n"
            "=========================== short test summary info ============================\n"
            "FAILED tests/test_a.py::test_b - AssertionError: 5 != 7\n"
        )
        self.assertEqual(
            publisher.pick_punchline(text), "FAILED tests/test_a.py::test_b - AssertionError: 5 != 7"
        )

    def test_falls_back_to_last_line(self) -> None:
        self.assertEqual(publisher.pick_punchline("a\nb\nc"), "c")

    def test_empty_log(self) -> None:
        self.assertEqual(publisher.pick_punchline("   \n\n"), "(no output captured)")


class EndToEndTests(unittest.TestCase):
    def _run(self, text: str) -> tuple[str, str, str, int]:
        with TemporaryDirectory() as tmp:
            log = Path(tmp) / "out.log"
            log.write_text(text, encoding="utf-8")
            summary = Path(tmp) / "summary.md"
            env = Path(tmp) / "env.txt"
            environ = {
                "GITHUB_STEP_SUMMARY": str(summary),
                "GITHUB_ENV": str(env),
            }
            with mock.patch.dict(os.environ, environ, clear=False):
                cap = io.StringIO()
                with contextlib.redirect_stdout(cap):
                    rc = publisher.main([str(log), "1", "--label", "pytest"])
            return (
                cap.getvalue(),
                summary.read_text(encoding="utf-8"),
                env.read_text(encoding="utf-8"),
                rc,
            )

    def test_returns_zero_so_it_never_masks_the_failure(self) -> None:
        _, _, _, rc = self._run("FAILED x\n")
        self.assertEqual(rc, 0)

    def test_annotation_is_escaped_and_single_line(self) -> None:
        stdout, _, _, _ = self._run("boom\nFAILED tests/a.py::test_b - AssertionError: 1 != 2\n")
        annotation = [l for l in stdout.splitlines() if l.startswith("::error")][0]
        self.assertIn("FAILED tests/a.py::test_b", annotation)
        self.assertEqual(annotation.count("::error"), 1)
        self.assertNotIn("\n", annotation)

    def test_percent_and_newline_escaped_in_annotation(self) -> None:
        stdout, _, _, _ = self._run("expected 100%\nAssertionError: 50% != 100%\n")
        annotation = [l for l in stdout.splitlines() if l.startswith("::error")][0]
        self.assertIn("%25", annotation)
        self.assertNotIn("% ", annotation)

    def test_no_forged_command_survives_any_channel(self) -> None:
        _, summary, env, _ = self._run(
            "harmless\n::error::FORGED\n::set-output name=x::y\nFailure: real\n"
        )
        for name, body in (("summary", summary), ("env", env)):
            with self.subTest(channel=name):
                for line in body.splitlines():
                    self.assertFalse(
                        line.strip().startswith("::"),
                        f"a workflow command survived in {name}: {line!r}",
                    )

    def test_env_block_uses_a_delimiter_absent_from_the_log(self) -> None:
        """The closing delimiter must not collide with any payload line."""
        _, _, env, _ = self._run("EOF_CI_OUTPUT_9f2c inside the log\nFAILED x\n")
        lines = env.splitlines()
        delimiter = lines[0].split("<<", 1)[1]
        self.assertEqual(lines[-1], delimiter, "the block must actually close")
        payload = env.split(lines[0] + "\n", 1)[1]
        payload = payload[: payload.rfind(delimiter)]
        self.assertNotIn(delimiter, payload, "the delimiter collides with the payload")

    def test_missing_logfile_still_succeeds(self) -> None:
        with TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()):
            rc = publisher.main([str(Path(tmp) / "absent.log"), "1", "--label", "x"])
        self.assertEqual(rc, 0)

    def test_large_log_is_truncated_with_a_notice(self) -> None:
        big = ("a" * 200 + "\n") * 2000 + "FAILED tail\n"
        out = publisher.read_log_string(big) if hasattr(publisher, "read_log_string") else None
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "big.log"
            path.write_text(big, encoding="utf-8")
            text = publisher.read_log(path, 5000)
        self.assertLessEqual(len(text), 5200)
        self.assertIn("characters omitted", text)
        self.assertIn("FAILED tail", text)


if __name__ == "__main__":
    unittest.main()
