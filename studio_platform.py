#!/usr/bin/env python3
"""Windows-through-WSL support: find the environment and adapt to it.

WSL is Linux, so the workbench runs there as it does on any other Linux host.
Three things differ, and this module is where they are found:

* the checkout may sit on a Windows drive mounted under ``/mnt``, which keeps
  no file modes, and is a network filesystem, where SQLite documents that its
  WAL journal does not work;
* a distribution has no browser of its own, while the Windows host reaches a
  loopback server through WSL's localhost forwarding;
* Docker is usually Docker Desktop's WSL 2 integration rather than a native
  engine, and WSL 1 has no user namespaces for the isolation backend.

A local page is opened in the browser the person is looking at: the Windows
one on WSL, the platform's own browser elsewhere, and none at all over SSH or
without a display, where the address is printed instead. Run this module to
do that for a server that is starting up:

    python3 studio_platform.py --wait-for 127.0.0.1:8765 http://127.0.0.1:8765/

Nothing here changes a readiness gate. It reports what it finds.
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import webbrowser
from collections.abc import Callable, Mapping
from pathlib import Path
from urllib.parse import urlsplit

_OSRELEASE = Path("/proc/sys/kernel/osrelease")
_MOUNTS = Path("/proc/self/mounts")
_WSL2_MARKER = Path("/run/WSL")

#: Filesystem types a Windows drive is mounted with.
_DRIVE_TYPES = frozenset({"drvfs", "9p", "virtiofs"})

#: An address that is safe to hand to a Windows command interpreter as one
#: argument: no whitespace, quotes, or shell metacharacters.
_SAFE_URL = re.compile(r"https?://[A-Za-z0-9._~:/?#\[\]@!+,=%-]+")

#: Variables that show the shell was reached over SSH.
_REMOTE_MARKERS = ("SSH_CONNECTION", "SSH_TTY", "SSH_CLIENT")


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def kernel_release() -> str:
    """Return the running kernel release, or an empty string."""
    return _read(_OSRELEASE).strip()


def is_wsl(environ: Mapping[str, str] | None = None, release: str | None = None) -> bool:
    """Return True when this process runs inside a WSL distribution."""
    env = os.environ if environ is None else environ
    if env.get("WSL_DISTRO_NAME") or env.get("WSL_INTEROP"):
        return True
    text = (kernel_release() if release is None else release).lower()
    return "microsoft" in text or "wsl" in text


def wsl_version(release: str | None = None, marker: bool | None = None) -> int | None:
    """Return 1 or 2 for a WSL kernel, and None for anything else.

    A WSL 2 kernel says so in its release string. The first WSL 2 kernels did
    not, and they are told apart from WSL 1 by ``/run/WSL``, which only a
    WSL 2 distribution has.
    """
    text = (kernel_release() if release is None else release).lower()
    if "wsl2" in text:
        return 2
    if "microsoft" not in text and "wsl" not in text:
        return None
    has_marker = _WSL2_MARKER.exists() if marker is None else marker
    return 2 if has_marker else 1


def windows_drive_mounts(mounts: str | None = None) -> list[str]:
    """Return the mount points that are Windows drives."""
    text = _read(_MOUNTS) if mounts is None else mounts
    found: set[str] = set()
    for line in text.splitlines():
        fields = line.split()
        if len(fields) < 4:
            continue
        mount_point, fs_type, options = fields[1], fields[2], fields[3]
        if fs_type == "drvfs" or (fs_type in _DRIVE_TYPES and "drvfs" in options.lower()):
            found.add(mount_point.replace("\\040", " "))
    return sorted(found)


def on_windows_drive(path: str | Path, mounts: list[str] | None = None) -> bool:
    """Return True when ``path`` is on a Windows drive mount."""
    target = Path(path).expanduser()
    try:
        target = target.resolve()
    except OSError:
        target = Path(os.path.abspath(target))
    points = windows_drive_mounts() if mounts is None else mounts
    return any(target == Path(point) or Path(point) in target.parents for point in points)


def browser_command(url: str, which: Callable[[str], str | None] | None = None) -> list[str] | None:
    """Return the argv that opens ``url`` in the Windows host browser.

    Only an http or https address made of characters that are safe to hand to
    a Windows command interpreter is accepted. The address is passed as one
    argument to a program that is looked up on PATH; nothing goes through a
    shell. ``None`` means there is no way to open it from here.
    """
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.netloc or not _SAFE_URL.fullmatch(url):
        return None
    lookup = shutil.which if which is None else which
    if lookup("wslview"):
        return ["wslview", url]
    if lookup("cmd.exe"):
        return ["cmd.exe", "/c", "start", "", url]
    if lookup("powershell.exe"):
        return ["powershell.exe", "-NoProfile", "-Command", "Start-Process", url]
    return None


def open_url(url: str, which: Callable[[str], str | None] | None = None) -> str | None:
    """Open a local page and return the program that was started.

    On WSL the Windows host browser is used, because a distribution has no
    browser and the host reaches a loopback server through localhost
    forwarding. Elsewhere the platform's default browser is used. ``None``
    means the address was refused or no browser could be started.
    """
    if not is_wsl():
        return "webbrowser" if webbrowser.open(url) else None
    command = browser_command(url, which)
    if command is None:
        return None
    try:
        subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        return None
    return command[0]


def local_session(environ: Mapping[str, str] | None = None) -> bool:
    """Return True when a browser opened here would show up on this machine.

    A WSL distribution opens the Windows browser, which is the same screen.
    An SSH session owns no browser, and a Linux shell without a display has
    none to open.
    """
    env = os.environ if environ is None else environ
    if any(env.get(name) for name in _REMOTE_MARKERS):
        return False
    if is_wsl(env):
        return True
    if sys.platform == "darwin" or os.name == "nt":
        return True
    return bool(env.get("DISPLAY") or env.get("WAYLAND_DISPLAY"))


def should_open(mode: str = "auto", environ: Mapping[str, str] | None = None) -> bool:
    """Return True when a page should be opened in a browser.

    ``"always"`` and ``"never"`` are the caller's decision; ``"auto"`` is
    this module's, and it is ``local_session``.
    """
    if mode == "always":
        return True
    if mode == "never":
        return False
    return local_session(environ)


def wait_for_port(host: str, port: int, timeout: float = 30.0) -> bool:
    """Return True once ``host:port`` accepts a connection, or the time is up."""
    deadline = time.monotonic() + max(timeout, 0.0)
    while True:
        try:
            with socket.create_connection((host, port), timeout=0.5):
                return True
        except OSError:
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.2)


def main(argv: list[str] | None = None) -> int:
    """Open a local page, once the server that serves it is listening."""
    parser = argparse.ArgumentParser(description="Open a local page in the browser this machine shows.")
    parser.add_argument("url", help="http or https address of the page")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--open", action="store_true", help="open even over SSH or without a display")
    mode.add_argument("--no-open", action="store_true", help="do not open a browser")
    parser.add_argument("--wait-for", metavar="HOST:PORT", help="wait until that address accepts connections")
    parser.add_argument("--timeout", type=float, default=30.0, help="seconds to wait for --wait-for (default 30)")
    arguments = parser.parse_args(argv)

    wanted = "always" if arguments.open else "never" if arguments.no_open else "auto"
    if not should_open(wanted):
        return 0
    if arguments.wait_for:
        host, _, port = arguments.wait_for.rpartition(":")
        if not wait_for_port(host.strip("[]"), int(port), arguments.timeout):
            return 0
    started = open_url(arguments.url)
    if started:
        where = "the Windows browser" if is_wsl() else "the default browser"
        print(f"Opened {arguments.url} in {where} ({started}).", flush=True)
        return 0
    if wanted == "always":
        print(f"No browser could be started; open {arguments.url} by hand.", file=sys.stderr, flush=True)
        return 1
    return 0


def advice(repo: str | Path, docker: bool | None = None) -> list[str]:
    """Return what a WSL host still needs, one sentence each."""
    if not is_wsl():
        return []
    notes: list[str] = []
    if wsl_version() == 1:
        notes.append(
            "WSL 1 has no user namespaces, so the isolation backends cannot run; "
            "convert the distribution with: wsl --set-version <distro> 2"
        )
    if on_windows_drive(repo):
        notes.append(
            f"{repo} is on a Windows drive mount, which keeps no file modes; SQLite documents that "
            "its WAL journal does not work over a network filesystem, and that mount is one; move "
            "the checkout into the Linux filesystem, for example ~/src/alphaevolve-studio"
        )
    have_docker = shutil.which("docker") is not None if docker is None else docker
    if not have_docker:
        notes.append(
            "Docker is not on PATH; turn on Docker Desktop's WSL integration for this "
            "distribution, or install Docker Engine inside it"
        )
    return notes


if __name__ == "__main__":
    raise SystemExit(main())
