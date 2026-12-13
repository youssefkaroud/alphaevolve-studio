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

Nothing here changes a readiness gate. It reports what it finds.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import webbrowser
from collections.abc import Callable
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


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def kernel_release() -> str:
    """Return the running kernel release, or an empty string."""
    return _read(_OSRELEASE).strip()


def is_wsl(environ: dict[str, str] | None = None, release: str | None = None) -> bool:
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
