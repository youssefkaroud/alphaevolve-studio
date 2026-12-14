from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

#: Stands in for run_task.py: reports its process group, then waits for SIGINT.
INTERRUPT_STUB = """\
import json, os, signal, sys, time
out = os.environ["STUB_OUT"]
def handler(signum, frame):
    with open(out, "w", encoding="utf-8") as fh:
        json.dump({"signal": signum}, fh)
    sys.exit(130)
signal.signal(signal.SIGINT, handler)
with open(out, "w", encoding="utf-8") as fh:
    json.dump({"ready": True, "pgid": os.getpgid(0)}, fh)
time.sleep(20)
"""

#: Stands in for run_task.py: records its arguments and exits with STUB_EXIT.
EXIT_STUB = """\
import os, sys
with open(os.environ["STUB_OUT"], "w", encoding="utf-8") as fh:
    fh.write(" ".join(sys.argv[1:]))
sys.exit(int(os.environ.get("STUB_EXIT", "0")))
"""


@unittest.skipUnless(shutil.which("bash"), "Bash is required for run_secure.sh tests")
class SecureLauncherGateTests(unittest.TestCase):
    def test_eval_only_is_blocked_before_docker_or_hidden_key_prompt(self) -> None:
        environment = os.environ.copy()
        environment.pop("GEMINI_API_KEY", None)
        completed = subprocess.run(
            [
                "bash",
                str(ROOT / "run_secure.sh"),
                str(ROOT / "tasks" / "sonar_fusion"),
                "--repo",
                str(ROOT / "missing-upstream-fixture"),
                "--eval-only",
            ],
            cwd=ROOT,
            env=environment,
            text=True,
            capture_output=True,
            timeout=10,
            check=False,
        )
        combined = completed.stdout + completed.stderr
        self.assertEqual(completed.returncode, 3, combined)
        self.assertIn("Candidate execution is blocked", combined)
        # The refusal must name what still blocks execution (the separate
        # checkout this fixture does not have), not the scoring and isolation
        # gates that now pass.
        self.assertIn("separate alphaevolve checkout", combined.lower())
        self.assertNotIn("adversarial isolation", combined.lower())
        self.assertNotIn("trusted scorer", combined.lower())
        self.assertNotIn("Gemini API key (input hidden)", combined)
        self.assertNotIn("docker info", combined)

    @staticmethod
    def _stub_python(directory: Path, script: str) -> Path:
        script_path = directory / "stub.py"
        script_path.write_text(script, encoding="utf-8")
        launcher = directory / "python"
        launcher.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script_path}" "$@"\n', encoding="utf-8")
        launcher.chmod(0o755)
        return launcher

    def test_the_exit_code_of_the_run_reaches_the_caller(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            directory = Path(temp_dir)
            stub = self._stub_python(directory, EXIT_STUB)
            environment = os.environ.copy()
            environment.update(PYTHON_BIN=str(stub), STUB_OUT=str(directory / "out.txt"), STUB_EXIT="42")
            completed = subprocess.run(
                ["bash", str(ROOT / "run_secure.sh"), str(ROOT / "tasks" / "sonar_fusion"), "--dry-run"],
                cwd=ROOT,
                env=environment,
                text=True,
                capture_output=True,
                timeout=10,
                check=False,
            )
            self.assertEqual(completed.returncode, 42, completed.stdout + completed.stderr)
            self.assertIn("run_task.py", (directory / "out.txt").read_text(encoding="utf-8"))

    def test_ctrl_c_reaches_the_run(self) -> None:
        """The run shares the terminal's process group, so an interrupt stops it."""
        with tempfile.TemporaryDirectory() as temp_dir:
            directory = Path(temp_dir)
            stub = self._stub_python(directory, INTERRUPT_STUB)
            out = directory / "out.json"
            environment = os.environ.copy()
            environment.update(PYTHON_BIN=str(stub), STUB_OUT=str(out))
            process = subprocess.Popen(
                ["bash", str(ROOT / "run_secure.sh"), str(ROOT / "tasks" / "sonar_fusion"), "--dry-run"],
                cwd=ROOT,
                env=environment,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                start_new_session=True,
            )

            def stop() -> None:
                if process.poll() is None:
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass

            self.addCleanup(stop)
            deadline = time.monotonic() + 10
            while not out.exists() and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertTrue(out.exists(), "the run never started")
            started = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(started["pgid"], process.pid, "the run left the terminal's process group")
            os.killpg(process.pid, signal.SIGINT)  # what Ctrl-C sends to the foreground group
            output = process.communicate(timeout=10)[0]
            self.assertEqual(process.returncode, 130, output)
            self.assertEqual(json.loads(out.read_text(encoding="utf-8"))["signal"], signal.SIGINT)


if __name__ == "__main__":
    unittest.main()
