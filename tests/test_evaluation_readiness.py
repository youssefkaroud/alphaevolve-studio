from __future__ import annotations

import contextlib
import io
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import evaluation_readiness  # noqa: E402
import run_task  # noqa: E402


class EvaluationReadinessTests(unittest.TestCase):
    def test_current_gate_is_fail_closed_by_default(self) -> None:
        result = evaluation_readiness.current_readiness()
        self.assertFalse(result["executionAllowed"])
        self.assertFalse(result["providerCallsMade"])
        self.assertEqual(result["mode"], "gated-local-evolution")
        gates = {gate["id"]: gate for gate in result["gates"]}
        # trusted-scoring was approved on 2026-12-08 (3/3 tasks migrated with
        # parity, adversarial matrix passing, enforce as the runner default).
        # Isolation stays blocked: no Docker-backed run on this host and rlimits
        # are per-process rather than cgroup caps.
        self.assertTrue(gates["trusted-scoring"]["passed"])
        self.assertEqual(gates["trusted-scoring"]["status"], "ready")
        self.assertFalse(gates["isolation-integration"]["passed"])

    def test_docker_and_runner_alone_do_not_open_candidate_execution(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            repo = Path(temp_dir)
            (repo / "src").mkdir()
            (repo / "src" / "run.py").write_text("# fixture\n", encoding="utf-8")
            with mock.patch.object(evaluation_readiness.shutil, "which", return_value="/usr/bin/docker"):
                result = evaluation_readiness.current_readiness(repo)
        self.assertFalse(result["executionAllowed"], "readiness booleans must remain false until evidence passes")

    def test_all_readiness_requirements_must_pass(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            repo = Path(temp_dir)
            (repo / "src").mkdir()
            (repo / "src" / "run.py").touch()
            with mock.patch.object(evaluation_readiness, "TRUSTED_TASK_SCORER_READY", True), \
                 mock.patch.object(evaluation_readiness, "DOCKER_ADVERSARIAL_INTEGRATION_PASSED", True), \
                 mock.patch.object(evaluation_readiness.shutil, "which", return_value="/usr/bin/docker"):
                result = evaluation_readiness.current_readiness(repo)
        self.assertTrue(result["executionAllowed"])

    def test_require_ready_exit_is_nonzero_while_gates_are_closed(self) -> None:
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            code = evaluation_readiness.main(["--require-ready"])
        self.assertEqual(code, 3)
        self.assertIn("Candidate execution is blocked", stderr.getvalue())
        # The message must name the gates that are actually still blocked, and
        # must not claim a passing gate is holding execution back.
        self.assertIn("Adversarial isolation integration tests", stderr.getvalue())
        self.assertNotIn("Independent trusted scorer", stderr.getvalue())

    def test_runner_gate_blocks_candidate_execution_but_allows_dry_run(self) -> None:
        self.assertIsNone(run_task.validate_candidate_execution_readiness(dry_run=True))
        with self.assertRaisesRegex(SystemExit, "Candidate execution is blocked"):
            run_task.validate_candidate_execution_readiness(dry_run=False)

    def test_direct_runner_eval_only_cannot_bypass_secure_wrapper_gate(self) -> None:
        completed = subprocess.run(
            [
                sys.executable,
                str(ROOT / "run_task.py"),
                str(ROOT / "tasks" / "sonar_fusion"),
                "--repo",
                str(ROOT / "missing-upstream-fixture"),
                "--eval-only",
            ],
            cwd=ROOT,
            text=True,
            capture_output=True,
            timeout=10,
            check=False,
        )
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("Candidate execution is blocked", completed.stderr)
        self.assertNotIn("GEMINI_API_KEY is absent", completed.stderr)

    def test_runner_gate_can_open_only_when_all_evidence_and_prerequisites_are_present(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            repo = Path(temp_dir)
            (repo / "src").mkdir()
            (repo / "src" / "run.py").touch()
            with mock.patch.object(evaluation_readiness, "TRUSTED_TASK_SCORER_READY", True), \
                 mock.patch.object(evaluation_readiness, "DOCKER_ADVERSARIAL_INTEGRATION_PASSED", True), \
                 mock.patch.object(evaluation_readiness.shutil, "which", return_value="/usr/bin/docker"):
                self.assertIsNone(
                    run_task.validate_candidate_execution_readiness(dry_run=False, repo=repo)
                )


if __name__ == "__main__":
    unittest.main()
