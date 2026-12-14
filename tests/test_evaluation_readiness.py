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

#: What the daemon probe returns when a test supplies a reachable daemon.
DAEMON_ANSWERED = (True, "the daemon answered `docker info` (Engine 29.4.2)")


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
                mock.patch.object(evaluation_readiness, "probe_docker_daemon", return_value=DAEMON_ANSWERED),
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
                mock.patch.object(evaluation_readiness, "probe_docker_daemon", return_value=DAEMON_ANSWERED),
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
                mock.patch.object(evaluation_readiness, "probe_docker_daemon", return_value=DAEMON_ANSWERED),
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
                mock.patch.object(evaluation_readiness, "probe_docker_daemon", return_value=DAEMON_ANSWERED),
            ):
                self.assertIsNone(run_task.validate_candidate_execution_readiness(dry_run=False, repo=repo))

    def test_the_docker_gate_probes_the_daemon_and_names_the_engine(self) -> None:
        with (
            mock.patch.object(evaluation_readiness.shutil, "which", return_value="/usr/bin/docker"),
            mock.patch.object(evaluation_readiness, "probe_docker_daemon", return_value=DAEMON_ANSWERED) as probe,
        ):
            result = evaluation_readiness.current_readiness()
        probe.assert_called_once_with("/usr/bin/docker")
        self.assertTrue(result["dockerDaemonProbed"])
        gate = next(gate for gate in result["gates"] if gate["id"] == "docker-runtime")
        self.assertTrue(gate["passed"])
        self.assertEqual(gate["status"], "ready")
        self.assertIn("Engine 29.4.2", gate["detail"])

    def test_a_silent_daemon_closes_the_docker_gate(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            repo = Path(temp_dir)
            (repo / "src").mkdir()
            (repo / "src" / "run.py").touch()
            with (
                mock.patch.dict(os.environ, {evaluation_readiness.EVIDENCE_ENV: ""}),
                mock.patch.object(evaluation_readiness.shutil, "which", return_value="/usr/bin/docker"),
                mock.patch.object(
                    evaluation_readiness,
                    "probe_docker_daemon",
                    return_value=(False, "the daemon did not answer `docker info` (exit status 1)"),
                ),
            ):
                result = evaluation_readiness.current_readiness(repo)
        gates = {gate["id"]: gate for gate in result["gates"]}
        self.assertTrue(gates["trusted-scoring"]["passed"])
        self.assertTrue(gates["isolation-integration"]["passed"])
        self.assertEqual(gates["official-runner"]["status"], "ready")
        self.assertTrue(result["dockerDaemonProbed"])
        self.assertFalse(gates["docker-runtime"]["passed"])
        self.assertEqual(gates["docker-runtime"]["status"], "unreachable")
        self.assertIn("exit status 1", gates["docker-runtime"]["detail"])
        self.assertFalse(result["executionAllowed"])

    def test_a_ready_host_reports_all_four_gates(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            repo = Path(temp_dir)
            (repo / "src").mkdir()
            (repo / "src" / "run.py").touch()
            with (
                mock.patch.dict(os.environ, {evaluation_readiness.EVIDENCE_ENV: ""}),
                mock.patch.object(evaluation_readiness.shutil, "which", return_value="/usr/bin/docker"),
                mock.patch.object(evaluation_readiness, "probe_docker_daemon", return_value=DAEMON_ANSWERED),
            ):
                result = evaluation_readiness.current_readiness(repo)
        self.assertTrue(result["executionAllowed"])
        self.assertEqual(
            [(gate["id"], gate["status"], gate["passed"]) for gate in result["gates"]],
            [
                ("trusted-scoring", "ready", True),
                ("isolation-integration", "ready", True),
                ("docker-runtime", "ready", True),
                ("official-runner", "ready", True),
            ],
        )
        self.assertNotIn(str(repo), result["gates"][-1]["detail"], "the detail must not echo the checkout path")

    def test_a_checkout_without_the_runner_is_not_configured(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            result = evaluation_readiness.current_readiness(Path(temp_dir))
        gate = next(gate for gate in result["gates"] if gate["id"] == "official-runner")
        self.assertFalse(gate["passed"])
        self.assertEqual(gate["status"], "not-configured")
        self.assertIn("ALPHAEVOLVE_REPO", gate["detail"])

    def test_no_docker_cli_means_no_probe(self) -> None:
        with (
            mock.patch.object(evaluation_readiness.shutil, "which", return_value=None),
            mock.patch.object(evaluation_readiness, "probe_docker_daemon") as probe,
        ):
            result = evaluation_readiness.current_readiness()
        probe.assert_not_called()
        self.assertFalse(result["dockerDaemonProbed"])
        gate = next(gate for gate in result["gates"] if gate["id"] == "docker-runtime")
        self.assertEqual(gate["status"], "missing")
        self.assertFalse(gate["passed"])

    def test_the_daemon_probe_is_read_only_bounded_and_quiet(self) -> None:
        answered = subprocess.CompletedProcess(args=[], returncode=0, stdout="29.4.2\n", stderr="")
        with mock.patch.object(evaluation_readiness.subprocess, "run", return_value=answered) as run:
            self.assertEqual(evaluation_readiness.probe_docker_daemon("/usr/bin/docker"), DAEMON_ANSWERED)
        run.assert_called_once_with(
            ["/usr/bin/docker", "info", "--format", "{{.ServerVersion}}"],
            capture_output=True,
            text=True,
            timeout=evaluation_readiness.DOCKER_PROBE_TIMEOUT_SECONDS,
            check=False,
        )

        refused = subprocess.CompletedProcess(
            args=[], returncode=1, stdout="", stderr="Cannot connect to the Docker daemon at tcp://user@host:2375"
        )
        with mock.patch.object(evaluation_readiness.subprocess, "run", return_value=refused):
            ok, detail = evaluation_readiness.probe_docker_daemon("/usr/bin/docker")
        self.assertFalse(ok)
        self.assertIn("exit status 1", detail)
        self.assertNotIn("tcp://", detail)

        odd = subprocess.CompletedProcess(args=[], returncode=0, stdout="29.4.2; echo hi\n", stderr="")
        with mock.patch.object(evaluation_readiness.subprocess, "run", return_value=odd):
            self.assertEqual(
                evaluation_readiness.probe_docker_daemon("/usr/bin/docker"),
                (True, "the daemon answered `docker info`"),
            )

        with mock.patch.object(
            evaluation_readiness.subprocess,
            "run",
            side_effect=subprocess.TimeoutExpired(cmd="docker", timeout=5),
        ):
            ok, detail = evaluation_readiness.probe_docker_daemon("/usr/bin/docker")
        self.assertFalse(ok)
        self.assertIn("within 5 s", detail)

        with mock.patch.object(evaluation_readiness.subprocess, "run", side_effect=OSError(13, "Permission denied")):
            ok, detail = evaluation_readiness.probe_docker_daemon("/usr/bin/docker")
        self.assertFalse(ok)
        self.assertIn("could not be started", detail)
        self.assertIn("Permission denied", detail)

    @unittest.skipIf(sys.platform == "win32", "a shell stub cannot be executed on Windows")
    def test_the_probe_runs_the_docker_command_for_real(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            fake = Path(temp_dir) / "docker"
            fake.write_text(
                '#!/bin/sh\nif [ "$1" = info ] && [ "$2" = --format ]; then echo 29.4.2; exit 0; fi\nexit 9\n',
                encoding="utf-8",
            )
            fake.chmod(0o755)
            self.assertEqual(evaluation_readiness.probe_docker_daemon(str(fake)), DAEMON_ANSWERED)


if __name__ == "__main__":
    unittest.main()
