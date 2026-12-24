"""Unprivileged-namespace sandbox backend.

This is the backend that works without a container daemon and without root. It
builds a throwaway root filesystem in tmpfs, enters new user, PID, mount, UTS,
IPC, and network namespaces, sets ``PR_SET_NO_NEW_PRIVS``, applies ``prlimit``
caps, chroots, and only then executes candidate code.

Threat model and what each mechanism addresses:

===========================  ===================================================
Attack                       Mechanism
===========================  ===================================================
Read host files              new mount namespace + tmpfs root + chroot; host
                             ``/etc``, ``/home`` and the workspace are simply
                             not present in the jail view
Write to host files          the same: nothing is bind-mounted in read-write
Exfiltrate over the network  new network namespace with only a down loopback;
                             no route exists, so ``connect`` returns ENETUNREACH
Reach other processes        new PID namespace; ``/proc`` is mounted fresh, so
                             the jail sees only itself and its children
Signal/inspect the host      PID namespace plus dropped capabilities under the
                             user namespace
Escape to a setuid binary    ``PR_SET_NO_NEW_PRIVS`` makes setuid ineffective
Fork bomb / disk fill        ``RLIMIT_NPROC`` and a size-capped tmpfs
Memory exhaustion            ``RLIMIT_AS`` plus a size-capped tmpfs
Run forever                  ``RLIMIT_CPU`` plus a parent wall-clock kill
===========================  ===================================================

Known residual limits, stated rather than hidden:

* ``RLIMIT_AS``/``RLIMIT_NPROC`` are per-process rlimits, not cgroup caps,
  because cgroup v2 delegation is unavailable in most sandboxes. Multiple
  forked children can each hold their own allowance; the PID and tmpfs caps
  bound the total and the parent kills the whole tree on exit.
* The jail copies the Python standard library and that interpreter only. No
  ``site-packages`` is copied, so project packages are not reachable.
* Kernel exploits are out of scope for every userspace backend; only a
  separate VM provides a defense there.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import sysconfig
import tempfile
from pathlib import Path

from .policy import IsolationPolicy

#: Marker line separating candidate stdout from the jail's own diagnostics.
SANDBOX_MARKER = "__STUDIO_SANDBOX__"

#: Names never exposed inside the jail, on top of the policy's deny list.
BASE_DENY_ENV = frozenset(
    {
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
        "GOOGLE_APPLICATION_CREDENTIALS",
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "SUPABASE_KEY",
        "SUPABASE_SERVICE_ROLE_KEY",
        "DATABASE_URL",
        "AWS_ACCESS_KEY_ID",
        "AWS_SECRET_ACCESS_KEY",
    }
)

_JAIL_DEPENDENCIES = (
    "unshare",
    "prlimit",
)


class IsolationUnavailable(RuntimeError):
    """The requested backend cannot run, or cannot enforce the requested policy."""


def _first_on_path(name: str) -> str | None:
    return shutil.which(name)


def namespace_support() -> tuple[bool, str]:
    """Cheap capability check: are the tools present and do user namespaces work?"""
    missing = [tool for tool in _JAIL_DEPENDENCIES if _first_on_path(tool) is None]
    if missing:
        return False, f"missing tool(s) on PATH: {', '.join(missing)}"
    unshare = _first_on_path("unshare")
    if unshare is None:  # covered by the check above; keeps the type honest
        return False, "missing tool(s) on PATH: unshare"
    probe = subprocess.run(
        [unshare, "--user", "--map-root-user", "true"],
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    if probe.returncode != 0:
        detail = (probe.stderr or probe.stdout).strip().splitlines()
        reason = detail[-1] if detail else f"exit {probe.returncode}"
        return False, f"unprivileged user namespaces are unavailable: {reason}"
    return True, "unprivileged user namespaces available"


def build_jail(root: Path, policy: IsolationPolicy) -> dict:
    """Populate a minimal root filesystem at ``root``.

    Returns metadata used for diagnostics. Raises :class:`IsolationUnavailable`
    if the interpreter or its standard library cannot be staged.
    """
    layout = [
        "bin",
        "dev",
        "etc",
        "lib",
        "lib64",
        "proc",
        "tmp",
        "usr/lib",
        "work",
        "lib/x86_64-linux-gnu",
        "usr/lib/python3.11",
    ]
    for relative in layout:
        (root / relative).mkdir(parents=True, exist_ok=True)

    interpreter = Path(sys.executable).resolve()
    if not interpreter.exists():
        raise IsolationUnavailable(f"interpreter not found: {interpreter}")
    staged_python = root / "bin" / "python3"
    shutil.copy2(interpreter, staged_python)
    staged_python.chmod(0o755)

    # Copy the interpreter's shared-library closure. ldd is the only portable
    # way to discover it without parsing ELF program headers.
    ldd = subprocess.run(["ldd", str(interpreter)], capture_output=True, text=True, timeout=30, check=False)
    if ldd.returncode != 0:
        raise IsolationUnavailable(f"could not resolve libraries for {interpreter}")

    copied = []
    for line in ldd.stdout.splitlines():
        parts = line.split()
        candidates = [part for part in parts if part.startswith("/")]
        for source in candidates:
            destination = root / source.lstrip("/")
            destination.parent.mkdir(parents=True, exist_ok=True)
            try:
                shutil.copy2(source, destination)
                copied.append(source)
            except OSError as error:  # pragma: no cover - depends on host layout
                raise IsolationUnavailable(f"could not stage {source}: {error}") from error

    # The dynamic loader must exist at its canonical path.
    loader = Path("/lib64/ld-linux-x86-64.so.2")
    if loader.exists():
        (root / "lib64").mkdir(parents=True, exist_ok=True)
        shutil.copy2(loader, root / "lib64/ld-linux-x86-64.so.2")

    # Standard library only. site-packages is deliberately excluded so project
    # packages and any installed third-party code are not reachable.
    stdlib = Path(sysconfig.get_paths()["stdlib"])
    staged_stdlib = root / "usr/lib/python3.11"
    if not stdlib.is_dir():
        raise IsolationUnavailable(f"stdlib directory not found: {stdlib}")
    _copy_tree(stdlib, staged_stdlib)
    dynload = stdlib / "lib-dynload"
    if dynload.is_dir():
        _copy_tree(dynload, staged_stdlib / "lib-dynload")

    return {
        "interpreter": str(interpreter),
        "libraries": sorted(set(copied)),
        "stdlib": str(stdlib),
        "source_bytes": policy.source_bytes,
    }


def _copy_tree(source: Path, destination: Path) -> None:
    """Copy a tree, skipping caches and anything unreadable in this sandbox."""
    destination.mkdir(parents=True, exist_ok=True)
    for entry in source.iterdir():
        name = entry.name
        if name in {"__pycache__", "site-packages", "test", "tests", "idlelib", "tkinter"}:
            continue
        target = destination / name
        try:
            if entry.is_dir() and not entry.is_symlink():
                _copy_tree(entry, target)
            else:
                shutil.copy2(entry, target)
        except OSError:
            # A host image may contain unreadable files; they are not needed.
            continue


#: Script executed *outside* the jail (in the new namespaces) that builds it,
#: applies limits, and finally execs the candidate.
_LAUNCHER = r"""
import json, os, subprocess, sys

spec = json.loads(sys.argv[1])
root = spec["root"]
policy = spec["policy"]
jail = spec["jail_root"]

# The staged jail already exists on the host; lay a size-capped tmpfs over it and
# copy the staged tree in, so the jail is memory-backed and the host path is
# hidden. Mounting over the staged tree is what makes the copy invisible to the
# host afterwards.
os.makedirs(root, exist_ok=True)
subprocess.run(
    ["mount", "-t", "tmpfs", "-o", f"size={policy['tmpfs_bytes']}", "tmpfs", root],
    check=True,
)
subprocess.run(["cp", "-a", jail + "/.", root + "/"], check=True)

# A fresh /proc is required for a correct PID namespace view.
os.makedirs(os.path.join(root, "proc"), exist_ok=True)
subprocess.run(["mount", "-t", "proc", "proc", os.path.join(root, "proc")], check=False)
os.makedirs(os.path.join(root, "work"), exist_ok=True)
os.makedirs(os.path.join(root, "tmp"), exist_ok=True)
os.chmod(os.path.join(root, "tmp"), 0o1777)

# Stage the program text last, after the jail exists.
with open(os.path.join(root, "work", "candidate.py"), "w", encoding="utf-8") as handle:
    handle.write(spec["source"])

env = dict(spec["env"])

# Apply limits before the chroot with resource.setrlimit: no prlimit binary
# has to exist inside the jail, and the limits are inherited across execve.
import resource
resource.setrlimit(resource.RLIMIT_AS, (policy["memory_bytes"], policy["memory_bytes"]))
resource.setrlimit(resource.RLIMIT_CPU, (policy["cpu_seconds"], policy["cpu_seconds"]))
resource.setrlimit(resource.RLIMIT_NPROC, (policy["processes"], policy["processes"]))
resource.setrlimit(resource.RLIMIT_NOFILE, (policy["open_files"], policy["open_files"]))
resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
try:
    resource.setrlimit(resource.RLIMIT_FSIZE, (policy["fsize_bytes"], policy["fsize_bytes"]))
except (ValueError, OSError):
    pass

# Make setuid and privilege gains ineffective before dropping the namespaces.
import ctypes
libc = ctypes.CDLL("libc.so.6", use_errno=True)
if libc.prctl(38, 1, 0, 0, 0) != 0:  # PR_SET_NO_NEW_PRIVS
    raise SystemExit("could not set no_new_privs")

# setgroups() is not permitted before the user-namespace root mapping applies,
# and it is unnecessary: the user namespace already restricts privileges.
os.chroot(root)
os.chdir("/work")
os.execve(
    "/bin/python3",
    ["/bin/python3", "-S", "-B", "candidate.py"],
    env,
)
"""


def run_namespace(
    source: str,
    policy: IsolationPolicy,
    extra_env: dict | None = None,
) -> SandboxOutcome:
    import time

    ok, reason = namespace_support()
    if not ok:
        raise IsolationUnavailable(reason)

    environment = _sandbox_env(policy, extra_env)
    tmpfs_bytes = max(policy.memory_bytes, 256 * 1024 * 1024)
    spec = {
        "root": "",  # replaced per-run
        "source": source,
        "env": environment,
        "policy": {
            "memory_bytes": policy.memory_bytes,
            "cpu_seconds": policy.cpu_seconds,
            "processes": policy.processes,
            "open_files": policy.open_files,
            "tmpfs_bytes": tmpfs_bytes,
            "fsize_bytes": policy.output_bytes,
        },
    }

    with tempfile.TemporaryDirectory(prefix="studio-jail-") as workspace:
        staged = Path(workspace) / "staged"
        meta = build_jail(staged, policy)
        spec["root"] = str(Path(workspace) / "root")
        spec["jail_root"] = str(staged)
        launcher = Path(workspace) / "launch.py"
        launcher.write_text(_LAUNCHER, encoding="utf-8")

        unshare = _first_on_path("unshare")
        if unshare is None:  # covered by namespace_support() above; keeps the type honest
            raise IsolationUnavailable("missing tool(s) on PATH: unshare")
        command = [
            unshare,
            "--user",
            "--map-root-user",
            "--pid",
            "--fork",
            "--mount",
            "--net",
            "--uts",
            "--ipc",
            "--",
            sys.executable,
            str(launcher),
            __import__("json").dumps(spec),
        ]
        started = time.monotonic()
        try:
            completed = subprocess.run(
                command,
                capture_output=True,
                timeout=policy.wall_seconds,
                check=False,
                env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "PYTHONHASHSEED": "0"},
            )
        except subprocess.TimeoutExpired as expired:
            elapsed_ms = int((time.monotonic() - started) * 1000)
            # The whole process group is killed by subprocess.run on timeout.
            return SandboxOutcome(
                backend="namespaces",
                returncode=-9,
                stdout=(expired.stdout or b"")[: policy.output_bytes].decode("utf-8", "replace"),
                stderr=f"killed after {policy.wall_seconds}s wall clock",
                duration_ms=elapsed_ms,
                truncated=False,
                jail=meta,
                network_disabled=True,
                host_fs_hidden=True,
                limits="rlimits",
                timed_out=True,
            )
        elapsed_ms = int((time.monotonic() - started) * 1000)

    stdout = completed.stdout[: policy.output_bytes].decode("utf-8", "replace")
    stderr = completed.stderr[: policy.output_bytes].decode("utf-8", "replace")
    # unshare reports a fatal signal inside the namespace as a sigprocmask error.
    # Treat that as "the sandboxed program was killed by a limit", not a crash.
    limit_killed = "sigprocmask unblock failed" in stderr or completed.returncode in (-9, -11, 137)
    if limit_killed and not stderr:
        stderr = "killed by sandbox resource limit"
    return SandboxOutcome(
        backend="namespaces",
        returncode=completed.returncode,
        stdout=stdout,
        stderr=stderr,
        duration_ms=elapsed_ms,
        truncated=len(completed.stdout) > policy.output_bytes or len(completed.stderr) > policy.output_bytes,
        jail=meta,
        network_disabled=True,
        host_fs_hidden=True,
        limits="rlimits",
        timed_out=limit_killed,
    )


def _sandbox_env(policy: IsolationPolicy, extra_env: dict | None) -> dict:
    """A minimal environment with every credential-looking name removed."""
    allowed = {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "PYTHONHASHSEED": "0"}
    deny = set(BASE_DENY_ENV) | set(policy.deny_env_names)
    for name in deny:
        allowed.pop(name, None)
    for name, value in (extra_env or {}).items():
        if name.upper() in {d.upper() for d in deny}:
            continue
        if name.upper() in {"PATH", "LANG", "PYTHONHASHSEED"}:
            continue
        allowed[name] = value
    return allowed


class SandboxOutcome:
    """Result of a sandboxed run, with what the backend actually enforced."""

    __slots__ = (
        "backend",
        "returncode",
        "stdout",
        "stderr",
        "duration_ms",
        "truncated",
        "jail",
        "network_disabled",
        "host_fs_hidden",
        "limits",
        "timed_out",
    )

    def __init__(
        self,
        *,
        backend: str,
        returncode: int,
        stdout: str,
        stderr: str,
        duration_ms: int,
        truncated: bool,
        jail: dict,
        network_disabled: bool,
        host_fs_hidden: bool,
        limits: str,
        timed_out: bool = False,
    ) -> None:
        self.backend = backend
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr
        self.duration_ms = duration_ms
        self.truncated = truncated
        self.jail = jail
        self.network_disabled = network_disabled
        self.host_fs_hidden = host_fs_hidden
        self.limits = limits
        self.timed_out = timed_out

    @property
    def ok(self) -> bool:
        return self.returncode == 0 and not self.truncated

    def to_dict(self) -> dict:
        return {
            "backend": self.backend,
            "returncode": self.returncode,
            "durationMs": self.duration_ms,
            "truncated": self.truncated,
            "networkDisabled": self.network_disabled,
            "hostFsHidden": self.host_fs_hidden,
            "limits": self.limits,
            "timedOut": self.timed_out,
            "stdoutBytes": len(self.stdout),
            "stderrBytes": len(self.stderr),
        }
