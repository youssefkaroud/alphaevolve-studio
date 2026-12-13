"""``studio_workspace`` finds the checkout an installed command works in."""

from __future__ import annotations

import contextlib
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import studio_workspace  # noqa: E402


def _make_checkout(path: Path) -> Path:
    """Create the three things that make a directory a Studio checkout."""
    (path / "tasks").mkdir(parents=True)
    (path / "templates").mkdir()
    (path / "studio.py").write_text('VERSION = "0.2.0"\n', encoding="utf-8")
    return path


class IsCheckoutTests(unittest.TestCase):
    def test_the_repository_is_a_checkout(self) -> None:
        self.assertTrue(studio_workspace.is_checkout(ROOT))

    def test_an_empty_directory_is_not(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            self.assertFalse(studio_workspace.is_checkout(Path(raw)))

    def test_every_part_is_required(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw).resolve()
            for missing in ("studio.py", "tasks", "templates"):
                with self.subTest(missing=missing):
                    checkout = _make_checkout(base / missing)
                    if missing == "studio.py":
                        (checkout / missing).unlink()
                    else:
                        (checkout / missing).rmdir()
                    self.assertFalse(studio_workspace.is_checkout(checkout))


class RootTests(unittest.TestCase):
    """The three ways a command finds its checkout, in the order it tries them."""

    def test_a_command_that_lives_in_a_checkout_uses_it(self) -> None:
        with mock.patch.dict(os.environ, {studio_workspace.ROOT_ENV: ""}):
            self.assertEqual(studio_workspace.root(), ROOT)

    def test_the_environment_variable_wins(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw).resolve()
            chosen = _make_checkout(base / "chosen")
            other = _make_checkout(base / "other")
            with mock.patch.dict(os.environ, {studio_workspace.ROOT_ENV: str(chosen)}):
                self.assertEqual(studio_workspace.root(other), chosen)

    def test_an_installed_copy_uses_the_checkout_it_is_run_in(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw).resolve()
            site = base / "site-packages"
            site.mkdir()
            checkout = _make_checkout(base / "src" / "alphaevolve-studio")
            deep = checkout / "tasks" / "demo"
            deep.mkdir()
            with (
                mock.patch.dict(os.environ, {studio_workspace.ROOT_ENV: ""}),
                mock.patch.object(studio_workspace, "__file__", str(site / "studio_workspace.py")),
            ):
                self.assertEqual(studio_workspace.root(checkout), checkout)
                self.assertEqual(studio_workspace.root(deep), checkout)
                self.assertEqual(studio_workspace.root(base), site)


class WiringTests(unittest.TestCase):
    def test_the_commands_share_the_workspace_root(self) -> None:
        import evaluation_readiness
        import new_task
        import studio
        import studio_api

        self.assertEqual(studio.HERE, ROOT)
        self.assertEqual(new_task.HERE, ROOT)
        self.assertEqual(studio_api.ROOT, ROOT)
        self.assertEqual(new_task.TEMPLATE_ROOT, ROOT / "templates")
        self.assertTrue(evaluation_readiness.trusted_scoring_coverage()["complete"])

    def test_catalog_says_where_it_looked_when_there_is_no_checkout(self) -> None:
        import studio

        out, err = io.StringIO(), io.StringIO()
        with (
            mock.patch.object(studio, "HERE", Path("/nonexistent-studio")),
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(err),
        ):
            self.assertEqual(studio._print_catalog("all", as_json=False), 0)
        self.assertIn("No task/template directories found.", out.getvalue())
        self.assertIn(studio_workspace.ROOT_ENV, err.getvalue())

    def test_catalog_says_when_the_variable_points_at_the_wrong_place(self) -> None:
        import studio

        err = io.StringIO()
        with (
            mock.patch.dict(os.environ, {studio_workspace.ROOT_ENV: "/nonexistent-studio"}),
            mock.patch.object(studio, "HERE", Path("/nonexistent-studio")),
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(err),
        ):
            self.assertEqual(studio._print_catalog("all", as_json=False), 0)
        self.assertIn("is set to /nonexistent-studio", err.getvalue())

    def test_doctor_warns_when_there_is_no_checkout(self) -> None:
        import studio

        out = io.StringIO()
        with mock.patch.object(studio, "HERE", Path("/nonexistent-studio")), contextlib.redirect_stdout(out):
            self.assertEqual(studio._doctor(None, probe_docker=False), 1)
        self.assertIn("WARN  /nonexistent-studio is not a Studio checkout", out.getvalue())


if __name__ == "__main__":
    unittest.main()
