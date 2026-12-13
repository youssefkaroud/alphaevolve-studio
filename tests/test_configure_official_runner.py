"""The helper that configures the official-runner gate must do exactly that.

It clones the upstream checkout outside this repository, writes one export
line, and (only when asked) adds one marked line to the user's ~/.bashrc.
"""

from __future__ import annotations

import os
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "tools" / "configure_official_runner.sh"

#: A stand-in for git that records what it was asked to do. It only ever
#: writes under an absolute destination, so a mistake cannot reach the repo.
FAKE_GIT = r"""#!/bin/sh
printf '%s\n' "$*" >> "$FAKE_GIT_LOG"
for dest do :; done
if [ "$1" = "clone" ]; then
  case "$dest" in
    /*) ;;
    *) printf 'refusing a relative destination: %s\n' "$dest" >&2; exit 3 ;;
  esac
  mkdir -p "$dest/src" "$dest/.git"
  if [ -z "${FAKE_GIT_NO_RUN_PY:-}" ]; then printf '# fixture\n' > "$dest/src/run.py"; fi
  exit 0
fi
if [ "$1" = "-C" ]; then
  shift 2
  case "$1" in
    status) if [ -n "${FAKE_GIT_DIRTY:-}" ]; then printf ' M src/run.py\n'; fi ;;
    rev-parse) printf 'c426949\n' ;;
  esac
fi
exit 0
"""


class ConfigureOfficialRunnerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = TemporaryDirectory(prefix="official-runner-")
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name) / "home"
        (self.home / "bin").mkdir(parents=True)
        git = self.home / "bin" / "git"
        git.write_text(FAKE_GIT, encoding="utf-8")
        git.chmod(0o755)
        self.log = Path(self.temp.name) / "git.log"
        # The script's default location, under this temporary home.
        self.checkout = self.home / "upstream" / "alphaevolve"
        self.env_file = self.home / ".config" / "alphaevolve-studio" / "env"
        self.environment = {
            "HOME": str(self.home),
            "PATH": f"{self.home / 'bin'}:{os.environ['PATH']}",
            "FAKE_GIT_LOG": str(self.log),
        }

    def _run(self, *arguments: str, **extra: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["bash", str(SCRIPT), *arguments],
            env={**self.environment, **extra},
            cwd=self.temp.name,
            text=True,
            capture_output=True,
            timeout=30,
            check=False,
        )

    def _git_calls(self) -> list[str]:
        return self.log.read_text(encoding="utf-8").splitlines() if self.log.exists() else []

    def test_clones_outside_the_repository_and_writes_one_export_line(self) -> None:
        completed = self._run()
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertTrue((self.checkout / "src" / "run.py").is_file())
        self.assertEqual(self.env_file.read_text(encoding="utf-8"), f"export ALPHAEVOLVE_REPO={self.checkout}\n")
        self.assertIn("official-runner: ready", completed.stdout)
        self.assertIn(str(self.checkout), completed.stdout)
        # Nothing in this repository and nothing in the user's shell is touched.
        self.assertFalse((self.home / ".bashrc").exists())
        self.assertEqual(len([call for call in self._git_calls() if call.startswith("clone")]), 1)

    def test_a_second_run_updates_the_checkout_and_does_not_clone_again(self) -> None:
        self.assertEqual(self._run().returncode, 0)
        self.assertEqual(self._run().returncode, 0)
        calls = self._git_calls()
        self.assertEqual(len([call for call in calls if call.startswith("clone")]), 1)
        self.assertEqual(len([call for call in calls if "fetch" in call]), 1)
        self.assertEqual(len([call for call in calls if "merge" in call]), 1)

    def test_bashrc_is_changed_once_and_only_when_asked(self) -> None:
        self.assertEqual(self._run("--bashrc").returncode, 0)
        self.assertEqual(self._run("--bashrc").returncode, 0)
        bashrc = (self.home / ".bashrc").read_text(encoding="utf-8")
        self.assertEqual(bashrc.count("# alphaevolve-studio: official runner"), 1)
        self.assertEqual(bashrc.count(f". {self.env_file}"), 1)
        # The line sources the file only if it exists, so a removed checkout
        # cannot break a new shell.
        self.assertIn(f"[ -f {self.env_file} ] && . {self.env_file}", bashrc)

    def test_a_checkout_with_local_changes_is_left_as_it_is(self) -> None:
        (self.checkout / "src").mkdir(parents=True)
        (self.checkout / ".git").mkdir()
        (self.checkout / "src" / "run.py").write_text("# fixture\n", encoding="utf-8")
        completed = self._run(FAKE_GIT_DIRTY="1")
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn("local changes", completed.stdout)
        calls = self._git_calls()
        self.assertFalse([call for call in calls if "fetch" in call or "merge" in call or call.startswith("clone")])

    def test_a_directory_that_is_not_an_alphaevolve_checkout_is_refused(self) -> None:
        completed = self._run(FAKE_GIT_NO_RUN_PY="1")
        self.assertEqual(completed.returncode, 1)
        self.assertIn("src/run.py", completed.stderr)
        self.assertFalse(self.env_file.exists())

    def test_a_checkout_inside_this_repository_is_refused(self) -> None:
        inside = ROOT / "upstream" / "alphaevolve"
        completed = self._run(str(inside))
        self.assertEqual(completed.returncode, 2)
        self.assertIn("outside this repository", completed.stderr)
        self.assertFalse(inside.exists())
        self.assertFalse(self.log.exists())
        self.assertFalse(self.env_file.exists())

    def test_help_prints_the_header_and_nothing_else(self) -> None:
        completed = self._run("--help")
        self.assertEqual(completed.returncode, 0)
        self.assertIn("tools/configure_official_runner.sh [CHECKOUT_DIR] [--bashrc]", completed.stdout)
        self.assertIn("~/.config/alphaevolve-studio/env", completed.stdout)
        self.assertNotIn("set -euo", completed.stdout)
        self.assertNotIn("#!/usr/bin/env", completed.stdout)
        self.assertFalse(self.log.exists())

    def test_unknown_arguments_are_refused(self) -> None:
        self.assertEqual(self._run("--no-such-option").returncode, 2)
        self.assertEqual(self._run(str(self.checkout), str(self.checkout)).returncode, 2)
        self.assertFalse(self.log.exists())


if __name__ == "__main__":
    unittest.main()
