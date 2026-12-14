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

#: Stands in for evaluation_readiness.py (gate open) and run_task.py (records what it was given).
GATED_RUN_STUB = """\
import json, os, sys
if sys.argv[1].endswith("evaluation_readiness.py"):
    sys.exit(0)
with open(os.environ["STUB_OUT"], "w", encoding="utf-8") as fh:
    json.dump({"argv": sys.argv[2:], "stdin": sys.stdin.read(), "env": dict(os.environ)}, fh)
"""

#: The key a test types at the hidden prompt; no real credential is ever used.
TYPED_KEY = "test-key-123"

#: Provider variables the launcher can export a key under.
KEY_VARIABLES = ("GEMINI_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "STUDIO_MODEL_API_KEY")


@unittest.skipUnless(shutil.which("bash"), "Bash is required for run_secure.sh tests")
class SecureLauncherGateTests(unittest.TestCase):
    def test_eval_only_is_blocked_before_the_hidden_key_prompt(self) -> None:
        """With Docker reachable, the readiness gate still refuses before any key IO."""
        task = str(ROOT / "tasks" / "sonar_fusion")
        repo = str(ROOT / "missing-upstream-fixture")
        with tempfile.TemporaryDirectory() as temp_dir:
            directory = Path(temp_dir)
            environment = self._clean_environment(
                PATH=str(self._fake_docker(directory)) + os.pathsep + os.environ.get("PATH", "")
            )
            completed = subprocess.run(
                ["bash", str(ROOT / "run_secure.sh"), task, "--repo", repo, "--eval-only"],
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

    def test_a_live_run_without_a_docker_daemon_stops_before_the_gate(self) -> None:
        """Docker access is checked first, so the `sg docker` re-entry can still run."""
        task = str(ROOT / "tasks" / "sonar_fusion")
        repo = str(ROOT / "missing-upstream-fixture")
        with tempfile.TemporaryDirectory() as temp_dir:
            directory = Path(temp_dir)
            bin_dir = directory / "bin"
            bin_dir.mkdir()
            for name, body in (("docker", "exit 1\n"), ("getent", "exit 2\n")):
                stub = bin_dir / name
                stub.write_text(f"#!/bin/sh\n{body}", encoding="utf-8")
                stub.chmod(0o755)
            marker = directory / "gate.txt"
            python_stub = directory / "python"
            python_stub.write_text('#!/bin/sh\necho gate >> "$STUB_MARKER"\nexit 0\n', encoding="utf-8")
            python_stub.chmod(0o755)
            environment = self._clean_environment(
                PYTHON_BIN=str(python_stub),
                STUB_MARKER=str(marker),
                PATH=str(bin_dir) + os.pathsep + os.environ.get("PATH", ""),
            )
            completed = subprocess.run(
                ["bash", str(ROOT / "run_secure.sh"), task, "--repo", repo, "--eval-only"],
                cwd=ROOT,
                env=environment,
                text=True,
                capture_output=True,
                timeout=10,
                check=False,
            )
            gate_ran = marker.exists()
        combined = completed.stdout + completed.stderr
        self.assertEqual(completed.returncode, 1, combined)
        self.assertIn("Docker is not accessible", combined)
        self.assertNotIn("input hidden", combined)
        self.assertFalse(gate_ran, "the readiness gate ran before the Docker check")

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

    @staticmethod
    def _fake_docker(directory: Path) -> Path:
        """A PATH entry whose ``docker info`` succeeds, so the launcher does not re-enter."""
        bin_dir = directory / "bin"
        bin_dir.mkdir()
        docker = bin_dir / "docker"
        docker.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        docker.chmod(0o755)
        return bin_dir

    @staticmethod
    def _clean_environment(**overrides: str) -> dict[str, str]:
        environment = os.environ.copy()
        for name in KEY_VARIABLES:
            environment.pop(name, None)
        environment.update(overrides)
        return environment

    def test_argument_gates_refuse_before_anything_starts(self) -> None:
        task = str(ROOT / "tasks" / "sonar_fusion")
        repo = str(ROOT / "missing-upstream-fixture")
        cases = [
            ([], "Usage:"),
            ([task, "--repo", repo, "--dry-run", "--provider", "mistral"], "Unknown --provider 'mistral'"),
            (
                [task, "--repo", repo, "--dry-run", "--api-key-env", "lower_case"],
                "--api-key-env must be an environment variable name",
            ),
            ([task, "--repo", repo, "--dry-run", "--eval-only"], "--dry-run and --eval-only cannot be combined."),
            ([task, "--repo", repo], "Refusing a live model run without --allow-paid-model-calls"),
        ]
        for args, message in cases:
            with self.subTest(args=args), tempfile.TemporaryDirectory() as temp_dir:
                directory = Path(temp_dir)
                marker = directory / "started.txt"
                stub = directory / "python"
                stub.write_text('#!/bin/sh\necho started >> "$STUB_MARKER"\nexit 1\n', encoding="utf-8")
                stub.chmod(0o755)
                environment = self._clean_environment(PYTHON_BIN=str(stub), STUB_MARKER=str(marker))
                completed = subprocess.run(
                    ["bash", str(ROOT / "run_secure.sh"), *args],
                    cwd=ROOT,
                    env=environment,
                    text=True,
                    capture_output=True,
                    timeout=10,
                    check=False,
                )
                combined = completed.stdout + completed.stderr
                self.assertEqual(completed.returncode, 2, combined)
                self.assertIn(message, combined)
                self.assertNotIn("input hidden", combined)
                self.assertFalse(marker.exists(), "the gate started a Python process")

    def test_the_typed_key_reaches_the_run_only_under_the_provider_variable(self) -> None:
        if sys.platform == "win32":
            self.skipTest("a pseudo-terminal is required to answer the hidden prompt")
        import pty

        task = str(ROOT / "tasks" / "sonar_fusion")
        repo = str(ROOT / "missing-upstream-fixture")
        cases = [
            ([], "GEMINI_API_KEY", "Gemini API key"),
            (["--provider", "gemini"], "GEMINI_API_KEY", "Gemini API key"),
            (["--provider", "openai"], "OPENAI_API_KEY", "OpenAI API key"),
            (["--provider=openai"], "OPENAI_API_KEY", "OpenAI API key"),
            (["--provider", "anthropic"], "ANTHROPIC_API_KEY", "Anthropic API key"),
            (["--provider", "generic-openai"], "STUDIO_MODEL_API_KEY", "generic-openai model API key"),
            (["--provider", "custom"], "STUDIO_MODEL_API_KEY", "custom model API key"),
            (["--provider", "openai", "--api-key-env", "MY_MODEL_KEY"], "MY_MODEL_KEY", "OpenAI API key"),
            (["--api-key-env=MY_MODEL_KEY"], "MY_MODEL_KEY", "Gemini API key"),
        ]
        for flags, variable, label in cases:
            with self.subTest(flags=flags), tempfile.TemporaryDirectory() as temp_dir:
                directory = Path(temp_dir)
                stub = self._stub_python(directory, GATED_RUN_STUB)
                out = directory / "run.json"
                environment = self._clean_environment(
                    PYTHON_BIN=str(stub),
                    STUB_OUT=str(out),
                    PATH=str(self._fake_docker(directory)) + os.pathsep + os.environ.get("PATH", ""),
                )
                master, slave = pty.openpty()
                try:
                    process = subprocess.Popen(
                        [
                            "bash",
                            str(ROOT / "run_secure.sh"),
                            task,
                            "--repo",
                            repo,
                            "--allow-paid-model-calls",
                            *flags,
                        ],
                        cwd=ROOT,
                        env=environment,
                        stdin=slave,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                        text=True,
                    )
                finally:
                    os.close(slave)
                try:
                    try:
                        os.write(master, f"{TYPED_KEY}\n".encode())
                    except OSError:
                        pass  # the launcher exited first; the assertions below say why
                    _stdout, stderr = process.communicate(timeout=10)
                finally:
                    os.close(master)
                    if process.poll() is None:
                        process.kill()
                        process.wait()
                self.assertEqual(process.returncode, 0, stderr)
                self.assertIn(f"{label} (input hidden)", stderr)
                record = json.loads(out.read_text(encoding="utf-8"))
                self.assertEqual(record["stdin"], "", "the run must not read the terminal")
                self.assertEqual(
                    {name for name, value in record["env"].items() if value == TYPED_KEY},
                    {variable},
                )
                self.assertIn("--allow-paid-model-calls", record["argv"])

    def test_a_key_already_in_the_environment_is_not_prompted_for(self) -> None:
        task = str(ROOT / "tasks" / "sonar_fusion")
        repo = str(ROOT / "missing-upstream-fixture")
        with tempfile.TemporaryDirectory() as temp_dir:
            directory = Path(temp_dir)
            stub = self._stub_python(directory, GATED_RUN_STUB)
            out = directory / "run.json"
            environment = self._clean_environment(
                PYTHON_BIN=str(stub),
                STUB_OUT=str(out),
                OPENAI_API_KEY="preset-key-456",
                PATH=str(self._fake_docker(directory)) + os.pathsep + os.environ.get("PATH", ""),
            )
            completed = subprocess.run(
                [
                    "bash",
                    str(ROOT / "run_secure.sh"),
                    task,
                    "--repo",
                    repo,
                    "--allow-paid-model-calls",
                    "--provider",
                    "openai",
                ],
                cwd=ROOT,
                env=environment,
                stdin=subprocess.DEVNULL,
                text=True,
                capture_output=True,
                timeout=10,
                check=False,
            )
            combined = completed.stdout + completed.stderr
            self.assertEqual(completed.returncode, 0, combined)
            self.assertNotIn("input hidden", combined)
            record = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(
                {name for name, value in record["env"].items() if value == "preset-key-456"},
                {"OPENAI_API_KEY"},
            )


if __name__ == "__main__":
    unittest.main()
