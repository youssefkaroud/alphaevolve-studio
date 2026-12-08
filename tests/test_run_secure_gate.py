from __future__ import annotations

import os
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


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
        # The refusal must name what still blocks execution (isolation), not the
        # scoring gate that now passes.
        self.assertIn("isolation", combined.lower())
        self.assertNotIn("trusted scorer", combined.lower())
        self.assertNotIn("Gemini API key (input hidden)", combined)
        self.assertNotIn("docker info", combined)


if __name__ == "__main__":
    unittest.main()
