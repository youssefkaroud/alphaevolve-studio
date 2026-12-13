from __future__ import annotations

import contextlib
import copy
import io
import json
import os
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
    def test_the_committed_evidence_opens_the_scoring_and_isolation_gates(self) -> None:
        with mock.patch.dict(os.environ, {evaluation_readiness.EVIDENCE_ENV: ""}):
            result = evaluation_readiness.current_readiness()
        self.assertFalse(result["providerCallsMade"])
        self.assertEqual(result["mode"], "gated-local-evolution")
        gates = {gate["id"]: gate for gate in result["gates"]}
        # trusted-scoring was approved on 2026-12-08 (3/3 tasks migrated with
        # parity, adversarial matrix passing, enforce as the runner default).
        self.assertTrue(gates["trusted-scoring"]["passed"])
        self.assertEqual(gates["trusted-scoring"]["status"], "ready")
        # isolation-integration was approved on 2026-12-13, on the Docker report
        # committed at docs/adversarial-evidence.json.
        self.assertTrue(gates["isolation-integration"]["passed"], gates["isolation-integration"]["detail"])
        self.assertEqual(gates["isolation-integration"]["status"], "ready")
        self.assertIn("docker", gates["isolation-integration"]["detail"])
        self.assertIn("cgroups", gates["isolation-integration"]["detail"])

    def test_the_gate_names_both_engines_the_committed_evidence_covers(self) -> None:
        with mock.patch.dict(os.environ, {evaluation_readiness.EVIDENCE_ENV: ""}):
            result = evaluation_readiness.current_readiness()
        gates = {gate["id"]: gate for gate in result["gates"]}
        detail = gates["isolation-integration"]["detail"]
        self.assertIn("Docker Engine 29.4.2 (ubuntu-latest)", detail)
        self.assertIn("Docker Engine 28.0.4 (ubuntu-24.04)", detail)
        self.assertIn("python@sha256:7032841967d0", detail)

    def _gates_with_evidence(self, primary: dict | None, cell: dict | None) -> dict:
        """The gates with the two evidence files replaced by the given reports."""
        with tempfile.TemporaryDirectory() as temp_dir:
            directory = Path(temp_dir)
            primary_path = directory / "primary.json"
            if primary is not None:
                primary_path.write_text(json.dumps(primary), encoding="utf-8")
            cell_path = directory / "cell.json"
            if cell is not None:
                cell_path.write_text(json.dumps(cell), encoding="utf-8")
            with (
                mock.patch.object(evaluation_readiness, "DEFAULT_EVIDENCE_PATH", primary_path),
                mock.patch.object(evaluation_readiness, "ADDITIONAL_EVIDENCE_PATHS", (cell_path,)),
                mock.patch.dict(os.environ, {evaluation_readiness.EVIDENCE_ENV: ""}),
            ):
                result = evaluation_readiness.current_readiness()
        return {gate["id"]: gate for gate in result["gates"]}

    @staticmethod
    def _committed(name: str) -> dict:
        return copy.deepcopy(json.loads((ROOT / "docs" / name).read_text(encoding="utf-8")))

    def test_both_committed_cells_open_the_isolation_gate(self) -> None:
        gates = self._gates_with_evidence(
            self._committed("adversarial-evidence.json"),
            self._committed("adversarial-evidence-ubuntu-24.04.json"),
        )
        self.assertTrue(gates["isolation-integration"]["passed"], gates["isolation-integration"]["detail"])

    def test_a_missing_second_cell_closes_the_isolation_gate(self) -> None:
        gates = self._gates_with_evidence(self._committed("adversarial-evidence.json"), None)
        self.assertFalse(gates["isolation-integration"]["passed"])
        self.assertIn("the declared coverage also needs", gates["isolation-integration"]["detail"])
        self.assertIn("cell.json", gates["isolation-integration"]["detail"])

    def test_an_unsafe_second_cell_closes_the_isolation_gate(self) -> None:
        cell = self._committed("adversarial-evidence-ubuntu-24.04.json")
        cell["safe"] = False
        cell["cases"][-1]["safe"] = False
        gates = self._gates_with_evidence(self._committed("adversarial-evidence.json"), cell)
        self.assertFalse(gates["isolation-integration"]["passed"])
        detail = gates["isolation-integration"]["detail"]
        self.assertIn("escaped on ubuntu-24.04 (Docker Engine 28.0.4)", detail)
        self.assertIn(cell["cases"][-1]["id"], detail)

    def test_evidence_for_another_jail_image_closes_the_isolation_gate(self) -> None:
        primary = self._committed("adversarial-evidence.json")
        primary["backend"]["probe"]["jail_image"] = "python:3.11-slim"
        gates = self._gates_with_evidence(primary, self._committed("adversarial-evidence-ubuntu-24.04.json"))
        self.assertFalse(gates["isolation-integration"]["passed"])
        self.assertIn("produced with jail image python:3.11-slim", gates["isolation-integration"]["detail"])

    def test_evidence_without_an_engine_version_closes_the_isolation_gate(self) -> None:
        primary = self._committed("adversarial-evidence.json")
        del primary["backend"]["probe"]["engine"]
        gates = self._gates_with_evidence(primary, self._committed("adversarial-evidence-ubuntu-24.04.json"))
        self.assertFalse(gates["isolation-integration"]["passed"])
        self.assertIn("does not record the Docker Engine version", gates["isolation-integration"]["detail"])

    def test_execution_stays_closed_without_docker_and_the_upstream_checkout(self) -> None:
        with (
            mock.patch.object(evaluation_readiness.shutil, "which", return_value=None),
            mock.patch.dict(os.environ, {"ALPHAEVOLVE_REPO": ""}),
        ):
            result = evaluation_readiness.current_readiness()
        self.assertFalse(result["executionAllowed"])
        gates = {gate["id"]: gate for gate in result["gates"]}
        self.assertEqual(gates["docker-runtime"]["status"], "missing")
        self.assertEqual(gates["official-runner"]["status"], "not-configured")

    def test_docker_and_runner_alone_do_not_open_candidate_execution(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            repo = Path(temp_dir)
            (repo / "src").mkdir()
            (repo / "src" / "run.py").write_text("# fixture\n", encoding="utf-8")
            missing = Path(temp_dir) / "no-such-evidence.json"
            with (
                mock.patch.object(evaluation_readiness, "DEFAULT_EVIDENCE_PATH", missing),
                mock.patch.dict(os.environ, {evaluation_readiness.EVIDENCE_ENV: ""}),
                mock.patch.object(evaluation_readiness.shutil, "which", return_value="/usr/bin/docker"),
            ):
                result = evaluation_readiness.current_readiness(repo)
        self.assertFalse(result["executionAllowed"], "readiness booleans must remain false until evidence passes")
        gates = {gate["id"]: gate for gate in result["gates"]}
        self.assertFalse(gates["isolation-integration"]["passed"])
        self.assertFalse(gates["trusted-scoring"]["passed"])

    def test_all_readiness_requirements_must_pass(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            repo = Path(temp_dir)
            (repo / "src").mkdir()
            (repo / "src" / "run.py").touch()
            with (
                mock.patch.object(evaluation_readiness, "TRUSTED_TASK_SCORER_READY", True),
                mock.patch.object(evaluation_readiness, "DOCKER_ADVERSARIAL_INTEGRATION_PASSED", True),
                mock.patch.object(evaluation_readiness.shutil, "which", return_value="/usr/bin/docker"),
            ):
                result = evaluation_readiness.current_readiness(repo)
        self.assertTrue(result["executionAllowed"])

    def test_the_committed_declarations_allow_execution_once_the_host_is_ready(self) -> None:
        # The declarations and the committed evidence are what they are; only
        # the host prerequisites are supplied here.
        with tempfile.TemporaryDirectory() as temp_dir:
            repo = Path(temp_dir)
            (repo / "src").mkdir()
            (repo / "src" / "run.py").touch()
            with (
                mock.patch.dict(os.environ, {evaluation_readiness.EVIDENCE_ENV: ""}),
                mock.patch.object(evaluation_readiness.shutil, "which", return_value="/usr/bin/docker"),
            ):
                result = evaluation_readiness.current_readiness(repo)
        self.assertTrue(result["executionAllowed"])

    def test_require_ready_exit_is_nonzero_while_gates_are_closed(self) -> None:
        stderr = io.StringIO()
        with (
            mock.patch.object(evaluation_readiness.shutil, "which", return_value=None),
            mock.patch.dict(os.environ, {"ALPHAEVOLVE_REPO": ""}),
            contextlib.redirect_stderr(stderr),
        ):
            code = evaluation_readiness.main(["--require-ready"])
        self.assertEqual(code, 3)
        self.assertIn("Candidate execution is blocked", stderr.getvalue())
        # The message must name the gates that are actually still blocked, and
        # must not claim a passing gate is holding execution back.
        self.assertIn("Docker runtime availability", stderr.getvalue())
        self.assertIn("Separate AlphaEvolve checkout", stderr.getvalue())
        self.assertNotIn("Adversarial isolation integration tests", stderr.getvalue())
        self.assertNotIn("Independent trusted scorer", stderr.getvalue())

    def test_runner_gate_blocks_candidate_execution_but_allows_dry_run(self) -> None:
        self.assertIsNone(run_task.validate_candidate_execution_readiness(dry_run=True))
        with (
            mock.patch.object(evaluation_readiness.shutil, "which", return_value=None),
            mock.patch.dict(os.environ, {"ALPHAEVOLVE_REPO": ""}),
        ):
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
            with (
                mock.patch.object(evaluation_readiness, "TRUSTED_TASK_SCORER_READY", True),
                mock.patch.object(evaluation_readiness, "DOCKER_ADVERSARIAL_INTEGRATION_PASSED", True),
                mock.patch.object(evaluation_readiness.shutil, "which", return_value="/usr/bin/docker"),
            ):
                self.assertIsNone(run_task.validate_candidate_execution_readiness(dry_run=False, repo=repo))


if __name__ == "__main__":
    unittest.main()
