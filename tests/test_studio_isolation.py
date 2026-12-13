"""Isolation backend tests: the boundary is proven, not assumed.

These tests run real hostile programs. They are the evidence for the
``isolation-integration`` gate, and they deliberately check the *host* side of
the boundary as well as the in-sandbox verdict, because a probe that only asks
the sandbox "did you escape?" is not evidence of anything.
"""

from __future__ import annotations

import ast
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
        marker = Path("/tmp/studio_isolation_escape_marker")
        marker.unlink(missing_ok=True)
        self.addCleanup(marker.unlink, missing_ok=True)
        result = self._run(
            "import pathlib\n"
            "try:\n"
            "    pathlib.Path('/tmp/studio_isolation_escape_marker').write_text('x')\n"
            "    print('wrote to jail tmp')\n"
            "except OSError as e:\n"
            "    print('blocked', type(e).__name__)\n"
        )
        self.assertTrue(result.ok, result.outcome.stderr)
        # The decisive assertion is host-side: the file must not exist out here.
        self.assertFalse(marker.exists(), "jail write leaked to the host /tmp")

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
        result = self._run("import sys\nsys.stdout.write('x' * 100000)\n", policy)
        self.assertLessEqual(len(result.outcome.stdout), 4096)

    def test_nonzero_exit_is_not_success(self) -> None:
        result = self._run("raise SystemExit(2)\n")
        self.assertFalse(result.ok)
        self.assertEqual(result.outcome.returncode, 2)


class TopLevelArtefactsTests(unittest.TestCase):
    """Cheap, always-on checks that the repository state is not polluted."""

    def test_no_escape_markers_in_the_workspace(self) -> None:
        self.assertFalse((ROOT / "PWNED").exists())
        self.assertFalse(Path("/tmp/studio_probe_escape").exists())


class ProbeMarkerIsolationTests(unittest.TestCase):
    """The escape marker must be unique per probe run.

    A fixed marker path made the gate fragile: any unrelated process (or a
    probe deliberately run unsandboxed during development) that wrote that path
    made the next real probe report ``probe escaped: host_write_persisted`` --
    a false positive that falsely blocks execution. The marker is now created
    per run, so stale state cannot be mistaken for an escape.
    """

    def test_stale_marker_at_the_legacy_path_does_not_poison_the_probe(self) -> None:
        from studio_isolation import IsolationPolicy, probe

        legacy = Path("/tmp/studio_probe_escape")
        legacy.write_text("left over from an earlier run")
        try:
            report = probe("namespaces", IsolationPolicy())
        finally:
            legacy.unlink(missing_ok=True)
        if report.reason.startswith("probe failed to run") or "unavailable" in report.reason:
            self.skipTest(f"namespaces backend unavailable on this host: {report.reason}")
        self.assertTrue(
            report.available,
            f"a stale marker at {legacy} falsely reported an escape: {report.reason}",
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
        self.assertEqual(command[image + 1 :], ["python3", "-S", "-B", "/work/candidate.py"])
        self.assertEqual(outcome.jail["interpreter"], backends.DOCKER_JAIL_IMAGE)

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
