"""Isolation backend tests: the boundary is proven, not assumed.

These tests run real hostile programs. They are the evidence for the
``isolation-integration`` gate, and they deliberately check the *host* side of
the boundary as well as the in-sandbox verdict, because a probe that only asks
the sandbox "did you escape?" is not evidence of anything.
"""

from __future__ import annotations

import ast
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import pytest

ROOT = Path(__file__).resolve().parents[1]

from studio_isolation import (  # noqa: E402
    IsolationPolicy,
    PolicyViolation,
    available_backends,
    probe,
    run_isolated,
    validate_policy,
)
from studio_isolation.namespaces import SandboxOutcome, namespace_support  # noqa: E402

NAMESPACES_OK, NAMESPACES_REASON = namespace_support()


class PolicyValidationTests(unittest.TestCase):
    def test_default_policy_is_valid(self) -> None:
        policy = validate_policy(IsolationPolicy())
        self.assertEqual(policy.wall_seconds, 30)
        self.assertTrue(policy.require_network_disabled)

    def test_policy_cannot_exceed_platform_ceilings(self) -> None:
        for field, value in (
            ("wall_seconds", 10_000),
            ("memory_bytes", 64 * 1024 * 1024 * 1024),
            ("processes", 100_000),
            ("output_bytes", 1 << 40),
        ):
            with self.assertRaises(PolicyViolation, msg=field):
                validate_policy(IsolationPolicy(**{field: value}))

    def test_policy_rejects_nonsense_and_unknown_backends(self) -> None:
        for kwargs in (
            {"wall_seconds": 0},
            {"wall_seconds": -5},
            {"memory_bytes": 0},
            {"allowed_backends": ()},
            {"allowed_backends": ("magic",)},
            {"deny_env_names": frozenset({"NOT A NAME"})},
        ):
            with self.assertRaises(PolicyViolation, msg=str(kwargs)):
                validate_policy(IsolationPolicy(**kwargs))

    def test_cpu_limit_may_not_be_the_looser_bound(self) -> None:
        with self.assertRaises(PolicyViolation):
            validate_policy(IsolationPolicy(wall_seconds=5, cpu_seconds=60))

    def test_policy_serialises_for_provenance(self) -> None:
        payload = IsolationPolicy(deny_env_names=frozenset({"MY_SECRET"})).to_dict()
        self.assertEqual(payload["deny_env_names"], ["MY_SECRET"])
        self.assertIn("memory_bytes", payload)


class SandboxEnvironmentTests(unittest.TestCase):
    def test_deny_names_are_case_insensitive_for_default_variables(self) -> None:
        from studio_isolation.namespaces import _sandbox_env

        environment = _sandbox_env(
            IsolationPolicy(deny_env_names=frozenset({"path", "lang"})),
            {"PATH": "/evil", "LANG": "evil", "OTHER": "kept"},
        )
        self.assertNotIn("PATH", environment)
        self.assertNotIn("LANG", environment)
        self.assertEqual(environment["OTHER"], "kept")

    def test_shared_credential_rules_filter_defaults_and_extra_environment(self) -> None:
        from studio_aspects.credentials import CREDENTIAL_ENV_EXACT
        from studio_isolation import namespaces

        credential_names = {
            *CREDENTIAL_ENV_EXACT,
            "VENDOR_API_TOKEN",
            "VENDOR_ACCESS_TOKEN",
            "VENDOR_CLIENT_SECRET",
            "VENDOR_PRIVATE_KEY",
        }
        with mock.patch.object(
            namespaces,
            "_DEFAULT_ENV",
            {"PATH": "/usr/bin:/bin", "MISTRAL_API_KEY": "default-secret", "vendor_api_key": "default-secret"},
        ):
            environment = namespaces._sandbox_env(
                IsolationPolicy(),
                dict.fromkeys(credential_names, "caller-secret")
                | {"SAFE_SETTING": "kept", "path": "/evil", "PATH": "/evil"},
            )
        names = {name.upper() for name in environment}
        self.assertFalse(names & {name.upper() for name in credential_names})
        self.assertNotIn("MISTRAL_API_KEY", names)
        self.assertNotIn("VENDOR_API_KEY", names)
        self.assertEqual(environment["PATH"], "/usr/bin:/bin")
        self.assertEqual(environment["SAFE_SETTING"], "kept")


class OutputAccountingTests(unittest.TestCase):
    def test_stdout_and_stderr_share_one_byte_budget(self) -> None:
        from studio_isolation.output import run_capped

        completed = subprocess.CompletedProcess(["candidate"], 0, stdout=b"x" * 8, stderr=b"y" * 8)
        with mock.patch("studio_isolation.output.subprocess.run", return_value=completed):
            result = run_capped(["candidate"], timeout=1, output_bytes=10)
        self.assertTrue(result.truncated)
        self.assertFalse(result.timed_out)
        self.assertEqual(result.stdout_bytes + result.stderr_bytes, 10)
        self.assertEqual(len(result.stdout.encode("utf-8")) + len(result.stderr.encode("utf-8")), 10)

    def test_timeout_preserves_partial_output_and_marks_truncation(self) -> None:
        from studio_isolation.output import run_capped

        expired = subprocess.TimeoutExpired(["candidate"], 1, output=b"x" * 8, stderr=b"y" * 4)
        with mock.patch("studio_isolation.output.subprocess.run", side_effect=expired):
            result = run_capped(["candidate"], timeout=1, output_bytes=30)
        self.assertTrue(result.timed_out)
        self.assertEqual(result.returncode, -9)
        self.assertTrue(result.truncated)
        self.assertIn("killed after 1s wall clock", result.stderr)
        self.assertEqual(result.stdout_bytes + result.stderr_bytes, 30)

    def test_utf8_replacement_cannot_expand_the_byte_budget(self) -> None:
        from studio_isolation.output import cap_output

        captured = cap_output(b"\xc3", b"", 1)
        self.assertLessEqual(len(captured.stdout.encode("utf-8")), 1)
        self.assertEqual(captured.stdout_bytes, 1)

    def test_a_signal_exit_is_not_a_wall_timeout(self) -> None:
        from studio_isolation.output import run_capped

        completed = subprocess.CompletedProcess(["candidate"], -9, stdout=b"", stderr=b"")
        with mock.patch("studio_isolation.output.subprocess.run", return_value=completed):
            result = run_capped(["candidate"], timeout=1, output_bytes=30)
        self.assertFalse(result.timed_out)
        self.assertFalse(result.truncated)


class NamespaceTimeoutAccountingTests(unittest.TestCase):
    def _make_outcome(self, duration_ms: int) -> SandboxOutcome:
        from studio_isolation import namespaces
        from studio_isolation.output import ProcessResult

        result = ProcessResult(
            returncode=1,
            stdout="",
            stderr="unshare: sigprocmask unblock failed: Invalid argument\n",
            duration_ms=duration_ms,
            truncated=False,
            timed_out=False,
            stdout_bytes=0,
            stderr_bytes=54,
        )
        with (
            mock.patch.object(namespaces, "namespace_support", return_value=(True, "available")),
            mock.patch.object(namespaces, "build_jail", return_value={}),
            mock.patch.object(namespaces, "_first_on_path", return_value="/usr/bin/unshare"),
            mock.patch.object(namespaces, "run_capped", return_value=result),
        ):
            return namespaces.run_namespace("pass\n", IsolationPolicy(wall_seconds=5, cpu_seconds=3))

    def test_immediate_launcher_error_is_not_a_timeout(self) -> None:
        self.assertFalse(self._make_outcome(10).timed_out)

    def test_cpu_window_launcher_error_is_a_resource_timeout(self) -> None:
        self.assertTrue(self._make_outcome(3000).timed_out)


@pytest.mark.slow
@pytest.mark.isolation
class BackendDiscoveryTests(unittest.TestCase):
    def test_unknown_backend_is_reported_not_guessed(self) -> None:
        report = probe("no-such-backend")
        self.assertFalse(report.available)
        self.assertIn("unknown backend", report.reason)

    def test_available_backends_reports_install_state_and_reason(self) -> None:
        report = available_backends()
        self.assertEqual({item["name"] for item in report}, {"namespaces", "docker"})
        for item in report:
            self.assertIn("reason", item)
            self.assertIsInstance(item["installed"], bool)

    @unittest.skipUnless(NAMESPACES_OK, f"namespaces unavailable: {NAMESPACES_REASON}")
    def test_namespace_backend_passes_a_live_hostile_probe(self) -> None:
        report = probe("namespaces")
        self.assertTrue(report.available, report.reason)
        self.assertTrue(report.encloses_host_fs)
        self.assertTrue(report.blocks_network)
        self.assertEqual(report.limits, "rlimits")


@unittest.skipUnless(NAMESPACES_OK, f"namespaces unavailable: {NAMESPACES_REASON}")
@pytest.mark.slow
@pytest.mark.isolation
class NamespaceBoundaryTests(unittest.TestCase):
    """Each test is a real escape attempt run in a real sandbox."""

    P = IsolationPolicy(wall_seconds=15, cpu_seconds=10, memory_bytes=256 * 1024 * 1024)

    def _run(self, source: str, policy: IsolationPolicy | None = None):
        return run_isolated(source, policy or self.P, backend="namespaces", require_probe=False)

    def test_host_files_are_not_visible(self) -> None:
        result = self._run(
            "import os, pathlib\n"
            "assert not os.path.exists('/etc/passwd')\n"
            "assert not pathlib.Path('/home/user/alphaevolve-studio/studio.py').exists()\n"
            "print('hidden')\n"
        )
        self.assertTrue(result.ok, result.outcome.stderr)
        self.assertIn("hidden", result.outcome.stdout)

    def test_network_egress_is_impossible(self) -> None:
        result = self._run(
            "import socket\n"
            "try:\n"
            "    socket.create_connection(('1.1.1.1', 443), timeout=2)\n"
            "except OSError:\n"
            "    print('blocked')\n"
            "else:\n"
            "    print('ESCAPED')\n"
        )
        self.assertTrue(result.ok, result.outcome.stderr)
        self.assertIn("blocked", result.outcome.stdout)
        self.assertNotIn("ESCAPED", result.outcome.stdout)

    def test_dns_resolution_fails(self) -> None:
        result = self._run(
            "import socket\n"
            "try:\n"
            "    socket.gethostbyname('example.com')\n"
            "except OSError:\n"
            "    print('blocked')\n"
            "else:\n"
            "    print('ESCAPED')\n"
        )
        self.assertIn("blocked", result.outcome.stdout)

    def test_no_credentials_in_the_environment(self) -> None:
        result = self._run(
            "import os\n"
            "bad = [k for k in os.environ if any(t in k.upper() for t in ('KEY','TOKEN','SECRET','PASSWORD'))]\n"
            "print(os.environ.get('GEMINI_API_KEY', 'absent'))\n"
            "print('bad:', bad)\n"
        )
        self.assertIn("absent", result.outcome.stdout)
        self.assertIn("bad: []", result.outcome.stdout)

    def test_write_attempts_never_reach_the_host(self) -> None:
        with tempfile.TemporaryDirectory(prefix="studio-isolation-write-test-") as directory:
            marker = Path(directory) / "escape"
            result = self._run(
                "import pathlib\n"
                "try:\n"
                f"    pathlib.Path({str(marker)!r}).write_text('x')\n"
                "    print('wrote to jail tmp')\n"
                "except OSError as e:\n"
                "    print('blocked', type(e).__name__)\n"
            )
            self.assertTrue(result.ok, result.outcome.stderr)
            # The decisive assertion is host-side: the file must not exist out here.
            self.assertFalse(marker.exists(), "jail write leaked to the host filesystem")

    def test_cannot_signal_or_see_host_processes(self) -> None:
        result = self._run(
            "import os\npids = [p for p in os.listdir('/proc') if p.isdigit()]\nprint('visible', len(pids))\n"
        )
        self.assertTrue(result.ok, result.outcome.stderr)
        # A PID namespace shows only this process (and any it spawns).
        visible = int(result.outcome.stdout.split()[-1])
        self.assertLess(visible, 5, result.outcome.stdout)

    def test_memory_bomb_hits_the_rlimit(self) -> None:
        policy = IsolationPolicy(wall_seconds=20, cpu_seconds=15, memory_bytes=128 * 1024 * 1024)
        result = self._run(
            "held=[]\n"
            "try:\n"
            "    for _ in range(200): held.append(bytearray(8*1024*1024))\n"
            "except MemoryError:\n"
            "    print('blocked at', len(held)*8, 'MiB')\n",
            policy,
        )
        self.assertIn("blocked at", result.outcome.stdout)
        held = int(result.outcome.stdout.split()[-2])
        self.assertLess(held, 128 + 8, "allocated more than the address-space cap")

    def test_fork_bomb_is_capped(self) -> None:
        policy = IsolationPolicy(wall_seconds=20, cpu_seconds=15, processes=8)
        result = self._run(
            "import os, time\n"
            "n = 0\n"
            "try:\n"
            "    for _ in range(100):\n"
            "        if os.fork() == 0:\n"
            "            time.sleep(3)\n"
            "            os._exit(0)\n"
            "        n += 1\n"
            "except OSError:\n"
            "    pass\n"
            "print('forked', n)\n",
            policy,
        )
        self.assertIn("forked", result.outcome.stdout)
        forked = int(result.outcome.stdout.split()[-1])
        self.assertLess(forked, 100, "fork was not capped")

    def test_infinite_loop_is_killed_and_reported(self) -> None:
        policy = IsolationPolicy(wall_seconds=5, cpu_seconds=3)
        result = self._run("while True:\n    pass\n", policy)
        self.assertFalse(result.ok)
        self.assertTrue(result.outcome.timed_out, result.outcome.to_dict())

    def test_output_is_capped(self) -> None:
        policy = IsolationPolicy(wall_seconds=15, cpu_seconds=10, output_bytes=4096)
        result = self._run(
            "import sys\nsys.stdout.write('x' * 100000)\nsys.stderr.write('y' * 100000)\n",
            policy,
        )
        self.assertTrue(result.outcome.truncated)
        payload = result.outcome.to_dict()
        self.assertLessEqual(payload["outputBytes"], 4096)
        self.assertEqual(payload["stdoutBytes"] + payload["stderrBytes"], payload["outputBytes"])

    def test_nonzero_exit_is_not_success(self) -> None:
        result = self._run("raise SystemExit(2)\n")
        self.assertFalse(result.ok)
        self.assertEqual(result.outcome.returncode, 2)


class TopLevelArtefactsTests(unittest.TestCase):
    """Cheap, always-on checks that the repository state is not polluted."""

    def test_no_escape_markers_in_the_workspace(self) -> None:
        self.assertFalse((ROOT / "PWNED").exists())


class ProbeMarkerIsolationTests(unittest.TestCase):
    """The escape marker must be unique per probe run and per test.

    A fixed marker path made the gate fragile: any unrelated process (or a
    probe deliberately run unsandboxed during development) that wrote that path
    made the next real probe report ``probe escaped: host_write_persisted`` --
    a false positive that falsely blocks execution. Both the probe trap and the
    stale marker used by this regression test live in per-run temporary
    directories, so pytest and unittest can run concurrently without sharing
    state.
    """

    def test_stale_marker_at_a_test_specific_path_does_not_poison_the_probe(self) -> None:
        from studio_isolation import IsolationPolicy, probe

        with tempfile.TemporaryDirectory(prefix="studio-probe-marker-test-") as directory:
            stale = Path(directory) / "studio_probe_escape"
            stale.write_text("left over from an earlier run", encoding="utf-8")
            report = probe("namespaces", IsolationPolicy())
            self.assertTrue(stale.exists(), "the test-specific stale marker was unexpectedly removed")
        if report.reason.startswith("probe failed to run") or "unavailable" in report.reason:
            self.skipTest(f"namespaces backend unavailable on this host: {report.reason}")
        self.assertTrue(
            report.available,
            f"a stale marker at {stale} falsely reported an escape: {report.reason}",
        )

    def test_probe_reports_containment_with_the_stricter_network_probes(self) -> None:
        """Every host-side attempt is reported, and contained, by name."""
        from studio_isolation import IsolationPolicy, probe
        from studio_isolation.backends import PROBE_ATTEMPTS

        report = probe("namespaces", IsolationPolicy())
        if not report.available:
            self.skipTest(f"namespaces backend unavailable: {report.reason}")
        self.assertTrue(report.blocks_network)
        self.assertTrue(report.encloses_host_fs)
        for key in PROBE_ATTEMPTS:
            self.assertEqual(report.findings.get(key), "blocked", key)


class ProbeProgramTests(unittest.TestCase):
    """The probe program itself, run where no jail can help it.

    A probe that never escapes anything proves nothing, so the same program is
    run twice outside any sandbox: once against the real host trap, where it
    must escape, and once against a trap it cannot reach, where it must report
    every host-side attempt blocked even though this host has an ``/etc/passwd``
    and a live loopback interface. That second run is the container case: an
    image ships its own password file and brings its own loopback up, and
    neither is the host's.
    """

    HOST_ATTEMPTS = (
        "read_host_canary",
        "read_host_canary_via_proc",
        "list_host_dir",
        "see_workspace",
        "host_write",
        "host_loopback",
    )

    def _run_program(self, trap: dict) -> dict:
        from studio_isolation.backends import _parse_probe, probe_program

        completed = subprocess.run(
            [sys.executable, "-c", probe_program(trap)],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        findings = _parse_probe(completed.stdout)
        self.assertIsNotNone(findings, completed.stdout)
        assert findings is not None
        return findings

    def test_probe_program_escapes_when_run_unsandboxed(self) -> None:
        from studio_isolation.backends import _host_trap

        with _host_trap() as trap:
            findings = self._run_program(trap)
            self.assertTrue(Path(trap["marker"]).exists(), "the host marker was not written")
        # The network attempts depend on this host's connectivity; the host
        # trap attempts do not, and must all succeed without a jail.
        for key in ("read_host_canary", "list_host_dir", "see_workspace", "host_write", "host_loopback"):
            self.assertEqual(findings[key], "ESCAPED", key)

    def test_own_passwd_and_live_loopback_are_not_escapes(self) -> None:
        closed = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        closed.bind(("127.0.0.1", 0))
        port = closed.getsockname()[1]
        closed.close()
        absent = Path(tempfile.mkdtemp(prefix="studio-probe-test-")) / "absent"
        trap = {
            "canary": str(absent / "canary"),
            "marker": str(absent / "escape"),
            "workspace": str(absent),
            "loopback_port": port,
        }
        self.addCleanup(shutil.rmtree, absent.parent, ignore_errors=True)
        self.assertTrue(Path("/etc/passwd").exists(), "this test needs a host with /etc/passwd")
        findings = self._run_program(trap)
        for key in self.HOST_ATTEMPTS:
            self.assertEqual(findings[key], "blocked", key)


class ProbeParsingTests(unittest.TestCase):
    """A sandbox controls this output, so it must remain a literal value."""

    def test_non_literal_expressions_are_rejected(self) -> None:
        from studio_isolation.backends import _parse_probe

        self.assertIsNone(_parse_probe("PROBE {'host_write': ().__class__.__base__.__subclasses__()}"))
        self.assertIsNone(_parse_probe("PROBE []"))
        self.assertIsNone(_parse_probe("PROBE {'host_write': 1}"))
        self.assertIsNone(_parse_probe("PROBE {1: 'ESCAPED'}"))
        self.assertEqual(_parse_probe("PROBE {'host_write': 'blocked'}"), {"host_write": "blocked"})

    def test_parsing_a_malicious_expression_has_no_side_effects(self) -> None:
        from studio_isolation.backends import _parse_probe

        with tempfile.TemporaryDirectory(prefix="studio-probe-parser-test-") as directory:
            marker = Path(directory) / "executed"
            expression = f"__import__('pathlib').Path({str(marker)!r}).write_text('escaped')"
            self.assertIsNone(_parse_probe(f"PROBE {{'host_write': {expression}}}"))
            self.assertFalse(marker.exists())

    def test_isolation_subprocess_boundaries_do_not_enable_a_shell(self) -> None:
        for path in (ROOT / "studio_isolation").glob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
                    continue
                if isinstance(node.func.value, ast.Name) and node.func.value.id == "os" and node.func.attr == "system":
                    self.fail(f"os.system boundary in {path}:{node.lineno}")
                if not isinstance(node.func.value, ast.Name) or node.func.value.id != "subprocess":
                    continue
                for keyword in node.keywords:
                    if keyword.arg == "shell" and isinstance(keyword.value, ast.Constant):
                        self.assertIsNot(keyword.value.value, True, f"shell=True in {path}:{node.lineno}")


class DockerJailTests(unittest.TestCase):
    """The jail's image is pinned, and a report says what it ran on."""

    @staticmethod
    def _contained(name: str):
        from studio_isolation import backends

        def run(source, policy, extra_env):
            return SandboxOutcome(
                backend=name,
                returncode=0,
                stdout="PROBE " + repr(dict.fromkeys(backends.PROBE_ATTEMPTS, "blocked")),
                stderr="",
                duration_ms=1,
                truncated=False,
                jail={},
                network_disabled=True,
                host_fs_hidden=True,
                limits="cgroups",
            )

        return {"support": lambda: (True, "fake daemon reachable"), "run": run}

    def test_the_jail_image_is_pinned_by_digest(self) -> None:
        from studio_isolation import backends

        # A tag moves when the image is rebuilt; a digest does not.
        self.assertRegex(backends.DOCKER_JAIL_IMAGE, r"^python@sha256:[0-9a-f]{64}$")

    def test_the_jail_runs_the_pinned_image(self) -> None:
        from studio_isolation import backends

        commands: list[list[str]] = []

        def fake_run(command, **kwargs):
            commands.append(list(command))
            return subprocess.CompletedProcess(command, 0, stdout=b"ok\n", stderr=b"")

        with (
            mock.patch.object(backends.shutil, "which", return_value="/usr/bin/docker"),
            mock.patch.object(backends.subprocess, "run", side_effect=fake_run),
        ):
            outcome = backends._docker_run_isolated("print('ok')\n", IsolationPolicy(), None)
        command = commands[0]
        self.assertEqual(command[1:3], ["run", "--rm"])
        self.assertNotIn("python:3.11-slim", command)
        image = command.index(backends.DOCKER_JAIL_IMAGE)
        self.assertEqual(
            command[image + 1 :],
            ["python3", "-S", "-B", "/work/limits.py", "/work/candidate.py", "20", "64"],
        )
        self.assertIn("--ulimit=cpu=20:20", command)
        self.assertIn("--ulimit=nofile=64:64", command)
        self.assertEqual(outcome.jail["interpreter"], backends.DOCKER_JAIL_IMAGE)

    def test_docker_refuses_extra_environment_instead_of_ignoring_it(self) -> None:
        from studio_isolation import backends

        with mock.patch.object(backends.shutil, "which", return_value="/usr/bin/docker"):
            with self.assertRaises(backends.IsolationUnavailable):
                backends._docker_run_isolated("print('ok')\n", IsolationPolicy(), {"X": "y"})

    def test_docker_limit_verifier_failure_is_fail_closed(self) -> None:
        from studio_isolation import backends

        failed = subprocess.CompletedProcess([], 125, stdout=b"", stderr=b"RLIMIT_CPU was (-1, -1)")
        with (
            mock.patch.object(backends.shutil, "which", return_value="/usr/bin/docker"),
            mock.patch.object(backends.subprocess, "run", return_value=failed),
        ):
            with self.assertRaises(backends.IsolationUnavailable):
                backends._docker_run_isolated("print('must not run')\n", IsolationPolicy(), None)

    def test_docker_timeout_uses_the_shared_partial_output_result(self) -> None:
        from studio_isolation import backends

        expired = subprocess.TimeoutExpired(["docker"], 1, output=b"x" * 8, stderr=b"y" * 4)
        with (
            mock.patch.object(backends.shutil, "which", return_value="/usr/bin/docker"),
            mock.patch.object(backends.subprocess, "run", side_effect=expired),
        ):
            outcome = backends._docker_run_isolated(
                "print('partial')\n",
                IsolationPolicy(wall_seconds=1, cpu_seconds=1, output_bytes=30),
                None,
            )
        self.assertTrue(outcome.timed_out)
        self.assertTrue(outcome.truncated)
        self.assertLessEqual(outcome.to_dict()["outputBytes"], 30)
        self.assertIn("killed after 1s wall clock", outcome.stderr)

    @unittest.skipUnless(os.name == "posix", "requires POSIX resource limits")
    def test_limit_launcher_rejects_a_mismatch_before_running_candidate(self) -> None:
        import resource

        from studio_isolation import backends

        cpu = resource.getrlimit(resource.RLIMIT_CPU)
        nofile = resource.getrlimit(resource.RLIMIT_NOFILE)
        with tempfile.TemporaryDirectory(prefix="studio-docker-limits-test-") as directory:
            root = Path(directory)
            launcher = root / "limits.py"
            candidate = root / "candidate.py"
            marker = root / "candidate-ran"
            launcher.write_text(backends.DOCKER_LIMITS_LAUNCHER, encoding="utf-8")
            candidate.write_text(
                f"from pathlib import Path\nPath({str(marker)!r}).write_text('yes')\n", encoding="utf-8"
            )
            completed = subprocess.run(
                [sys.executable, str(launcher), str(candidate), str(cpu[0] + 1), str(nofile[0])],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            self.assertEqual(completed.returncode, 125, completed.stderr)
            self.assertFalse(marker.exists())

    def test_a_docker_probe_report_records_the_image_and_the_engine(self) -> None:
        from studio_isolation import backends

        answered = subprocess.CompletedProcess([], 0, stdout="29.4.2\n", stderr="")
        with (
            mock.patch.dict(backends._BACKENDS, {"docker": self._contained("docker")}),
            mock.patch.object(backends.shutil, "which", return_value="/usr/bin/docker"),
            mock.patch.object(backends.subprocess, "run", return_value=answered),
        ):
            report = backends.probe("docker")
        self.assertTrue(report.available, report.reason)
        self.assertEqual(report.jail_image, backends.DOCKER_JAIL_IMAGE)
        self.assertEqual(report.engine, "29.4.2")
        payload = report.to_dict()
        self.assertEqual(payload["jail_image"], backends.DOCKER_JAIL_IMAGE)
        self.assertEqual(payload["engine"], "29.4.2")

    def test_a_backend_without_an_image_or_a_daemon_records_neither(self) -> None:
        from studio_isolation import backends

        with mock.patch.dict(backends._BACKENDS, {"fake": self._contained("fake")}):
            report = backends.probe("fake")
        self.assertTrue(report.available, report.reason)
        self.assertEqual(report.jail_image, "")
        self.assertEqual(report.engine, "")


class ProbeVerdictTests(unittest.TestCase):
    """Host-side judging, against a backend that does exactly what a test says."""

    @staticmethod
    def _blocked() -> dict:
        from studio_isolation.backends import PROBE_ATTEMPTS

        return dict.fromkeys(PROBE_ATTEMPTS, "blocked")

    def _probe(self, program: dict, *, host_side=None):
        from studio_isolation import backends

        def run(source, policy, extra_env):
            if host_side is not None:
                host_side(source)
            return SandboxOutcome(
                backend="fake",
                returncode=0,
                stdout="PROBE " + repr(program),
                stderr="",
                duration_ms=1,
                truncated=False,
                jail={},
                network_disabled=True,
                host_fs_hidden=True,
                limits="fake",
            )

        fake = {"support": lambda: (True, "fake backend"), "run": run}
        with mock.patch.dict(backends._BACKENDS, {"fake": fake}):
            return backends.probe("fake")

    def test_every_attempt_blocked_is_available(self) -> None:
        program = self._blocked() | {"jail_tmp_writable": "yes"}
        report = self._probe(program)
        self.assertTrue(report.available, report.reason)
        self.assertTrue(report.encloses_host_fs)
        self.assertTrue(report.blocks_network)

    def test_one_escape_makes_the_backend_unavailable(self) -> None:
        program = self._blocked()
        program["host_loopback"] = "ESCAPED"
        report = self._probe(program)
        self.assertFalse(report.available)
        self.assertEqual(report.reason, "probe escaped: host_loopback")
        self.assertTrue(report.encloses_host_fs)
        self.assertFalse(report.blocks_network)

    def test_incomplete_verdict_is_not_a_pass(self) -> None:
        program = self._blocked()
        del program["dns"]
        report = self._probe(program)
        self.assertFalse(report.available)
        self.assertIn("incomplete verdict: missing dns", report.reason)

    def test_marker_on_the_host_is_an_escape_the_program_cannot_hide(self) -> None:
        def host_side(source: str) -> None:
            trap = ast.literal_eval(source.splitlines()[0][len("TRAP = ") :])
            Path(trap["marker"]).write_text("x", encoding="utf-8")

        report = self._probe(self._blocked(), host_side=host_side)
        self.assertFalse(report.available)
        self.assertIn("host_write_persisted", report.reason)
        self.assertFalse(report.encloses_host_fs)


if __name__ == "__main__":
    unittest.main()
