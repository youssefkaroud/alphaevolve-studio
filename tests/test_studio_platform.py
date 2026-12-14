"""Windows-through-WSL support: what ``studio_platform`` finds and reports.

The module reads three things it cannot be given on a Linux CI runner: a WSL
kernel release, the mount table of a WSL distribution, and the Windows
interoperability programs on PATH. Every function takes them as arguments, so
the tests below feed it recorded values instead of the host's own.
"""

from __future__ import annotations

import contextlib
import io
import os
import re
import socket
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import studio_platform  # noqa: E402

#: A mount table with both kinds of Windows drive mount WSL uses, a 9p mount
#: that is not a drive, and the Linux root.
MOUNTS = """\
C:\\ /mnt/c 9p rw,noatime,dirsync,aname=drvfs;path=C:\\;uid=1000;gid=1000;symlinkroot=/mnt/,mmap,access=client,msize=65536,trans=fd,rfd=5,wfd=5 0 0
/dev/sdc / ext4 rw,relatime,errors=remount-ro 0 0
none /usr/lib/wsl/drivers 9p ro,noatime,dirsync,aname=drivers;fmask=555;flock=off 0 0
D:\\ /drvfs/d drvfs rw,noatime,uid=1000,gid=1000 0 0
"""

PAGE = "http://127.0.0.1:8766/"


def _only(*names: str):
    """A ``which`` that finds exactly ``names``."""
    return lambda name: f"/usr/bin/{name}" if name in names else None


class DetectionTests(unittest.TestCase):
    def test_a_plain_linux_kernel_is_not_wsl(self) -> None:
        self.assertFalse(studio_platform.is_wsl({}, "6.8.0-45-generic"))

    def test_a_microsoft_kernel_is_wsl(self) -> None:
        self.assertTrue(studio_platform.is_wsl({}, "5.15.153.1-microsoft-standard-WSL2"))

    def test_the_distribution_variable_is_enough(self) -> None:
        self.assertTrue(studio_platform.is_wsl({"WSL_DISTRO_NAME": "Ubuntu"}, "6.8.0-45-generic"))

    def test_a_wsl2_kernel_says_so_in_its_release(self) -> None:
        self.assertEqual(studio_platform.wsl_version("5.15.153.1-microsoft-standard-WSL2", marker=False), 2)

    def test_an_early_wsl2_kernel_is_told_apart_by_the_marker(self) -> None:
        self.assertEqual(studio_platform.wsl_version("4.19.84-microsoft-standard", marker=True), 2)

    def test_a_wsl1_kernel_has_no_marker(self) -> None:
        self.assertEqual(studio_platform.wsl_version("4.4.0-19041-Microsoft", marker=False), 1)

    def test_a_plain_kernel_has_no_version(self) -> None:
        self.assertIsNone(studio_platform.wsl_version("6.8.0-45-generic", marker=True))


class MountTests(unittest.TestCase):
    def test_only_drive_mounts_are_returned(self) -> None:
        self.assertEqual(studio_platform.windows_drive_mounts(MOUNTS), ["/drvfs/d", "/mnt/c"])

    def test_a_path_under_a_drive_is_on_a_drive(self) -> None:
        self.assertTrue(studio_platform.on_windows_drive("/mnt/c/src/alphaevolve-studio", ["/mnt/c"]))

    def test_the_mount_point_itself_counts(self) -> None:
        self.assertTrue(studio_platform.on_windows_drive("/mnt/c", ["/mnt/c"]))

    def test_a_path_in_the_linux_filesystem_is_not(self) -> None:
        self.assertFalse(studio_platform.on_windows_drive("/home/user/src/alphaevolve-studio", ["/mnt/c"]))

    def test_a_similar_prefix_is_not_a_match(self) -> None:
        self.assertFalse(studio_platform.on_windows_drive("/mnt/camera", ["/mnt/c"]))

    def test_the_real_mount_table_parses(self) -> None:
        """On this host the list is empty or a set of mount points."""
        for point in studio_platform.windows_drive_mounts():
            self.assertTrue(point.startswith("/"))


class BrowserCommandTests(unittest.TestCase):
    def test_wslview_is_preferred(self) -> None:
        self.assertEqual(
            studio_platform.browser_command(PAGE, _only("wslview", "cmd.exe")),
            ["wslview", PAGE],
        )

    def test_cmd_is_the_fallback(self) -> None:
        self.assertEqual(
            studio_platform.browser_command(PAGE, _only("cmd.exe")),
            ["cmd.exe", "/c", "start", "", PAGE],
        )

    def test_powershell_is_the_last_resort(self) -> None:
        self.assertEqual(
            studio_platform.browser_command(PAGE, _only("powershell.exe")),
            ["powershell.exe", "-NoProfile", "-Command", "Start-Process", PAGE],
        )

    def test_without_an_interop_program_there_is_no_command(self) -> None:
        self.assertIsNone(studio_platform.browser_command(PAGE, _only()))

    def test_an_ipv6_loopback_address_is_accepted(self) -> None:
        self.assertEqual(
            studio_platform.browser_command("http://[::1]:8766/", _only("wslview")),
            ["wslview", "http://[::1]:8766/"],
        )

    def test_only_safe_http_addresses_are_accepted(self) -> None:
        for url in (
            "file:///etc/passwd",
            "javascript:alert(1)",
            "http://",
            "http://127.0.0.1:8766/; rm -rf /",
            "http://127.0.0.1:8766/?a=1&b=2",
            'http://127.0.0.1:8766/" quoted',
            "http://127.0.0.1:8766/$(id)",
        ):
            with self.subTest(url=url):
                self.assertIsNone(studio_platform.browser_command(url, _only("wslview", "cmd.exe")))


class OpenUrlTests(unittest.TestCase):
    def test_on_wsl_the_windows_browser_is_started(self) -> None:
        started: list[list[str]] = []
        with (
            mock.patch.object(studio_platform, "is_wsl", return_value=True),
            mock.patch.object(studio_platform, "browser_command", return_value=["wslview", PAGE]),
            mock.patch.object(studio_platform.subprocess, "Popen", side_effect=lambda argv, **_: started.append(argv)),
        ):
            self.assertEqual(studio_platform.open_url(PAGE), "wslview")
        self.assertEqual(started, [["wslview", PAGE]])

    def test_a_program_that_cannot_be_started_is_reported(self) -> None:
        with (
            mock.patch.object(studio_platform, "is_wsl", return_value=True),
            mock.patch.object(studio_platform, "browser_command", return_value=["wslview", PAGE]),
            mock.patch.object(studio_platform.subprocess, "Popen", side_effect=OSError("not found")),
        ):
            self.assertIsNone(studio_platform.open_url(PAGE))

    def test_elsewhere_the_platform_browser_is_used(self) -> None:
        with (
            mock.patch.object(studio_platform, "is_wsl", return_value=False),
            mock.patch.object(studio_platform.webbrowser, "open", return_value=True),
        ):
            self.assertEqual(studio_platform.open_url(PAGE), "webbrowser")

    def test_no_browser_at_all_is_reported(self) -> None:
        with (
            mock.patch.object(studio_platform, "is_wsl", return_value=False),
            mock.patch.object(studio_platform.webbrowser, "open", return_value=False),
        ):
            self.assertIsNone(studio_platform.open_url(PAGE))


class LocalSessionTests(unittest.TestCase):
    """A browser opened here shows up on this machine, or it does not."""

    def _session(self, environ: dict[str, str], *, wsl: bool = False) -> bool:
        with mock.patch.object(studio_platform, "is_wsl", return_value=wsl):
            return studio_platform.local_session(environ)

    def test_a_desktop_shell_is_a_local_session(self) -> None:
        self.assertTrue(self._session({"DISPLAY": ":0"}))

    def test_a_wayland_shell_is_a_local_session(self) -> None:
        self.assertTrue(self._session({"WAYLAND_DISPLAY": "wayland-0"}))

    def test_a_shell_without_a_display_is_not(self) -> None:
        self.assertFalse(self._session({}))

    def test_ssh_owns_no_browser(self) -> None:
        for marker in ("SSH_CONNECTION", "SSH_TTY", "SSH_CLIENT"):
            with self.subTest(marker=marker):
                self.assertFalse(self._session({"DISPLAY": ":0", marker: "10.0.0.1 22 10.0.0.2 22"}))

    def test_wsl_opens_the_windows_browser(self) -> None:
        self.assertTrue(self._session({}, wsl=True))

    def test_wsl_reached_over_ssh_opens_nothing(self) -> None:
        self.assertFalse(self._session({"SSH_TTY": "/dev/pts/0"}, wsl=True))

    def test_macos_has_a_browser_without_a_display_variable(self) -> None:
        with mock.patch.object(studio_platform.sys, "platform", "darwin"):
            self.assertTrue(self._session({}))


class ShouldOpenTests(unittest.TestCase):
    def test_never_and_always_are_the_callers_decision(self) -> None:
        self.assertFalse(studio_platform.should_open("never", {"DISPLAY": ":0"}))
        self.assertTrue(studio_platform.should_open("always", {"SSH_CONNECTION": "10.0.0.1 22 10.0.0.2 22"}))

    def test_auto_is_the_local_session(self) -> None:
        environ = {"SSH_TTY": "/dev/pts/1"}
        with mock.patch.object(studio_platform, "local_session", return_value=False) as session:
            self.assertFalse(studio_platform.should_open("auto", environ))
        session.assert_called_once_with(environ)


class WaitForPortTests(unittest.TestCase):
    def test_a_listening_port_is_found(self) -> None:
        with socket.socket() as server:
            server.bind(("127.0.0.1", 0))
            server.listen(1)
            host, port = server.getsockname()
            self.assertTrue(studio_platform.wait_for_port(host, port, timeout=2.0))

    def test_a_closed_port_times_out(self) -> None:
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        self.assertFalse(studio_platform.wait_for_port("127.0.0.1", port, timeout=0.3))


class MainTests(unittest.TestCase):
    """``python3 studio_platform.py URL`` opens the page, or stays silent."""

    def test_no_open_never_starts_a_browser(self) -> None:
        with mock.patch.object(studio_platform, "open_url") as opener:
            self.assertEqual(studio_platform.main(["--no-open", PAGE]), 0)
        opener.assert_not_called()

    def test_an_ssh_session_opens_nothing_by_default(self) -> None:
        with (
            mock.patch.dict(os.environ, {"SSH_CONNECTION": "10.0.0.1 22 10.0.0.2 22"}),
            mock.patch.object(studio_platform, "is_wsl", return_value=False),
            mock.patch.object(studio_platform, "open_url") as opener,
        ):
            self.assertEqual(studio_platform.main([PAGE]), 0)
        opener.assert_not_called()

    def test_open_starts_a_browser_and_says_which(self) -> None:
        out = io.StringIO()
        with (
            mock.patch.object(studio_platform, "is_wsl", return_value=True),
            mock.patch.object(studio_platform, "open_url", return_value="wslview") as opener,
            contextlib.redirect_stdout(out),
        ):
            self.assertEqual(studio_platform.main(["--open", PAGE]), 0)
        opener.assert_called_once_with(PAGE)
        self.assertIn("Windows browser (wslview)", out.getvalue())

    def test_a_browser_that_cannot_be_started_fails_only_when_forced(self) -> None:
        err = io.StringIO()
        with (
            mock.patch.object(studio_platform, "is_wsl", return_value=False),
            mock.patch.object(studio_platform, "local_session", return_value=False),
            mock.patch.object(studio_platform, "open_url", return_value=None) as opener,
            contextlib.redirect_stderr(err),
        ):
            self.assertEqual(studio_platform.main(["--open", PAGE]), 1)
            self.assertEqual(studio_platform.main([PAGE]), 0)
        self.assertEqual(opener.call_count, 1)
        self.assertIn(PAGE, err.getvalue())

    def test_the_page_is_opened_only_after_the_port_listens(self) -> None:
        with (
            mock.patch.object(studio_platform, "local_session", return_value=True),
            mock.patch.object(studio_platform, "wait_for_port", return_value=False) as waiter,
            mock.patch.object(studio_platform, "open_url") as opener,
        ):
            arguments = ["--wait-for", "127.0.0.1:8765", "--timeout", "1", PAGE]
            self.assertEqual(studio_platform.main(arguments), 0)
            waiter.assert_called_once_with("127.0.0.1", 8765, 1.0)
            opener.assert_not_called()
            waiter.return_value = True
            self.assertEqual(studio_platform.main(arguments), 0)
            opener.assert_called_once_with(PAGE)


class AdviceTests(unittest.TestCase):
    def _advice(self, *, wsl: bool, version: int | None = 2, drive: bool = False, docker: bool = True) -> list[str]:
        with (
            mock.patch.object(studio_platform, "is_wsl", return_value=wsl),
            mock.patch.object(studio_platform, "wsl_version", return_value=version),
            mock.patch.object(studio_platform, "on_windows_drive", return_value=drive),
        ):
            return studio_platform.advice("/home/user/src/alphaevolve-studio", docker=docker)

    def test_a_linux_host_gets_no_advice(self) -> None:
        self.assertEqual(self._advice(wsl=False, drive=True, docker=False), [])

    def test_a_ready_wsl2_host_gets_no_advice(self) -> None:
        self.assertEqual(self._advice(wsl=True), [])

    def test_a_checkout_on_a_windows_drive_is_reported(self) -> None:
        notes = self._advice(wsl=True, drive=True)
        self.assertEqual(len(notes), 1)
        self.assertIn("Windows drive mount", notes[0])
        self.assertIn("WAL journal", notes[0])

    def test_wsl1_is_reported(self) -> None:
        notes = self._advice(wsl=True, version=1)
        self.assertEqual(len(notes), 1)
        self.assertIn("WSL 1", notes[0])

    def test_missing_docker_is_reported(self) -> None:
        notes = self._advice(wsl=True, docker=False)
        self.assertEqual(len(notes), 1)
        self.assertIn("Docker Desktop", notes[0])

    def test_every_problem_is_listed(self) -> None:
        self.assertEqual(len(self._advice(wsl=True, version=1, drive=True, docker=False)), 3)


class WiringTests(unittest.TestCase):
    """The three callers say the WSL-specific thing, and only on WSL."""

    def test_doctor_reports_a_wsl_host(self) -> None:
        import studio

        output = io.StringIO()
        with (
            mock.patch.object(studio_platform, "is_wsl", return_value=True),
            mock.patch.object(studio_platform, "wsl_version", return_value=2),
            mock.patch.object(studio_platform, "advice", return_value=["the checkout is on a Windows drive mount"]),
            mock.patch.object(studio_platform, "browser_command", return_value=["wslview", PAGE]),
            contextlib.redirect_stdout(output),
        ):
            result = studio._doctor(None, probe_docker=False)
        text = output.getvalue()
        self.assertEqual(result, 1)
        self.assertIn("Windows Subsystem for Linux 2", text)
        self.assertIn("WARN  the checkout is on a Windows drive mount", text)
        self.assertIn("wslview", text)

    def test_doctor_says_nothing_about_wsl_on_a_linux_host(self) -> None:
        import studio

        output = io.StringIO()
        with mock.patch.object(studio_platform, "is_wsl", return_value=False), contextlib.redirect_stdout(output):
            result = studio._doctor(None, probe_docker=False)
        self.assertEqual(result, 0)
        self.assertNotIn("WSL", output.getvalue())

    def test_the_docker_gate_names_the_wsl_route_when_docker_is_missing(self) -> None:
        import evaluation_readiness

        with (
            mock.patch.object(evaluation_readiness.shutil, "which", return_value=None),
            mock.patch.object(studio_platform, "is_wsl", return_value=True),
        ):
            readiness = evaluation_readiness.current_readiness()
        gate = next(gate for gate in readiness["gates"] if gate["id"] == "docker-runtime")
        self.assertEqual(gate["status"], "missing")
        self.assertIn("WSL integration", gate["detail"])

    def test_the_launcher_takes_open_and_no_open(self) -> None:
        launcher = ROOT / "run_local_studio.sh"
        usage = subprocess.run(["bash", str(launcher), "--help"], capture_output=True, text=True, check=False)
        self.assertEqual(usage.returncode, 0, usage.stderr)
        self.assertIn("--no-open", usage.stdout)
        unknown = subprocess.run(["bash", str(launcher), "--bogus"], capture_output=True, text=True, check=False)
        self.assertEqual(unknown.returncode, 2)
        self.assertIn("Unknown option", unknown.stderr)

    def test_the_launcher_requires_the_python_floor_the_cli_requires(self) -> None:
        import studio

        text = (ROOT / "run_local_studio.sh").read_text(encoding="utf-8")
        match = re.search(r"sys\.version_info >= \((\d+), (\d+)\)", text)
        self.assertIsNotNone(match, "the launcher has no Python floor check")
        self.assertEqual((int(match.group(1)), int(match.group(2))), tuple(studio.MIN_PYTHON))

    def test_the_launcher_hands_the_checkout_to_the_server(self) -> None:
        text = (ROOT / "run_local_studio.sh").read_text(encoding="utf-8")
        self.assertIn('export ALPHAEVOLVE_STUDIO_ROOT="$HERE"', text)
        self.assertIn('"$PYTHON_BIN" "$HERE/studio_platform.py"', text)

    def test_the_docker_gate_is_unchanged_on_a_linux_host(self) -> None:
        import evaluation_readiness

        with (
            mock.patch.object(evaluation_readiness.shutil, "which", return_value=None),
            mock.patch.object(studio_platform, "is_wsl", return_value=False),
        ):
            readiness = evaluation_readiness.current_readiness()
        gate = next(gate for gate in readiness["gates"] if gate["id"] == "docker-runtime")
        self.assertNotIn("WSL", gate["detail"])


if __name__ == "__main__":
    unittest.main()
