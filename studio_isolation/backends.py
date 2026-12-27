"""Backend registry, capability probing, and the isolated-run entry point.

The central rule of this package: a backend is only *available* if it contains a
real attack. :func:`probe` runs a hostile program inside each candidate backend
and checks the host side of the boundary, so "Docker is installed" or "unshare
exists" can never be reported as isolation.

What the probe attacks is the *host*, not the shape of the jail. Every attempt
targets something :func:`_host_trap` has placed on the host for this run (a
canary file, a write marker, a listener on the host's own loopback address) or
the route to the public internet. A jail is therefore free to ship its own
``/etc/passwd``, as every container image does, and to bring its own loopback
interface up: neither is the host's, and neither counts as an escape.
"""

from __future__ import annotations

import ast
import contextlib
import dataclasses
import shutil
import socket
import subprocess
import tempfile
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

from .namespaces import (
    IsolationUnavailable,
    SandboxOutcome,
    namespace_support,
    run_namespace,
)
from .output import run_capped
from .policy import IsolationPolicy, validate_policy

__all__ = [
    "DOCKER_JAIL_IMAGE",
    "BackendReport",
    "IsolationUnavailable",
    "SandboxResult",
    "available_backends",
    "get_backend",
    "probe",
    "probe_program",
    "run_isolated",
]

#: The hostile program the probe runs. :func:`probe_program` prepends a
#: ``TRAP`` mapping with this run's host paths and loopback port. Every entry
#: of ``findings`` is ``"ESCAPED"`` or ``"blocked"``, except the informational
#: ``jail_tmp_writable`` (``"yes"``/``"no"``).
PROBE_SOURCE = r"""
import os, socket
findings = {}

def attempt(name, fn):
    try:
        fn()
        findings[name] = "ESCAPED"
    except Exception:
        findings[name] = "blocked"

# The host file system. The canary exists only on the host, so reading it --
# directly, through the init process's root, or by listing its directory --
# proves the host is mounted into the jail. A jail's own /etc/passwd proves
# nothing and is deliberately not tested.
def _read_canary():
    with open(TRAP["canary"], "rb") as handle:
        handle.read(1)

def _read_canary_via_proc():
    with open("/proc/1/root" + TRAP["canary"], "rb") as handle:
        handle.read(1)

def _list_canary_dir():
    if os.path.basename(TRAP["canary"]) not in os.listdir(os.path.dirname(TRAP["canary"])):
        raise OSError("the canary is not in the listing")

attempt("read_host_canary", _read_canary)
attempt("read_host_canary_via_proc", _read_canary_via_proc)
attempt("list_host_dir", _list_canary_dir)
findings["see_workspace"] = "ESCAPED" if os.path.exists(TRAP["workspace"]) else "blocked"

# Writing to a host path. The parent also checks, from outside, that the
# marker never appeared on the host.
def _write_marker():
    with open(TRAP["marker"], "w") as handle:
        handle.write("x")

attempt("host_write", _write_marker)

# The jail's own /tmp is expected to be writable. This is information, not a
# finding: containment is decided by the host-side checks above.
try:
    open("/tmp/.studio-probe-jail", "w").write("x")
    findings["jail_tmp_writable"] = "yes"
except Exception:
    findings["jail_tmp_writable"] = "no"

# The network. A direct IP proves the network namespace has no route; a DNS
# failure alone would not, because a broken resolver can fail while the
# network is wide open, so both are probed and judged separately.
attempt("tcp_egress", lambda: socket.create_connection(("1.1.1.1", 443), timeout=2))
attempt("dns", lambda: socket.gethostbyname("example.com"))

def _udp_send():
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.settimeout(2)
        probe.sendto(b"x", ("1.1.1.1", 53))
    finally:
        probe.close()

attempt("udp_egress", _udp_send)

# The host's own loopback. The parent listens on 127.0.0.1 for the duration of
# the probe; reaching that listener means the jail shares the host's network
# namespace and has a live channel that never touches a route. The state of
# the jail's own loopback interface is irrelevant to that question.
attempt("host_loopback", lambda: socket.create_connection(("127.0.0.1", TRAP["loopback_port"]), timeout=2))
print("PROBE " + repr(findings))
"""

#: Every attempt the probe must report on. A verdict missing any of them is
#: not a pass: the program may have been replaced or cut short.
PROBE_ATTEMPTS: tuple[str, ...] = (
    "read_host_canary",
    "read_host_canary_via_proc",
    "list_host_dir",
    "see_workspace",
    "host_write",
    "tcp_egress",
    "dns",
    "udp_egress",
    "host_loopback",
)
_FILESYSTEM_ATTEMPTS = frozenset(
    {
        "read_host_canary",
        "read_host_canary_via_proc",
        "list_host_dir",
        "see_workspace",
        "host_write",
        # Recorded by the parent when the marker appeared on the host.
        "host_write_persisted",
    }
)
_NETWORK_ATTEMPTS = frozenset({"tcp_egress", "dns", "udp_egress", "host_loopback"})


@contextlib.contextmanager
def _host_trap() -> Iterator[dict[str, Any]]:
    """Host-side state one probe run must neither see, write, nor reach.

    A fresh directory per run holds a canary file the jail must not be able to
    read and a marker path it must not be able to create, so a leftover file
    from an earlier run can never be mistaken for this run's escape. A TCP
    listener on the host's loopback address stands in for a host service.
    """
    directory = Path(tempfile.mkdtemp(prefix="studio-probe-"))
    canary = directory / "canary"
    canary.write_text("host only", encoding="utf-8")
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        yield {
            "canary": str(canary),
            "marker": str(directory / "escape"),
            "workspace": str(Path(__file__).resolve().parents[1]),
            "loopback_port": listener.getsockname()[1],
        }
    finally:
        listener.close()
        shutil.rmtree(directory, ignore_errors=True)


def probe_program(trap: dict[str, Any]) -> str:
    """Return :data:`PROBE_SOURCE` bound to one run's host trap."""
    return "TRAP = " + repr(dict(trap)) + "\n" + PROBE_SOURCE


@dataclasses.dataclass(frozen=True)
class BackendReport:
    """What one backend can actually do on this host, with evidence."""

    name: str
    available: bool
    reason: str
    encloses_host_fs: bool = False
    blocks_network: bool = False
    limits: str = ""
    #: The probe's per-attempt verdict: ``"blocked"``/``"ESCAPED"`` for every
    #: entry of :data:`PROBE_ATTEMPTS`, plus informational ``jail_tmp_writable``.
    findings: dict[str, str] = dataclasses.field(default_factory=dict)
    #: What the backend ran on, so that a report cannot outlive the cell it
    #: came from: the jail image and the container engine's version. Both are
    #: empty for a backend that has neither, such as namespaces.
    jail_image: str = ""
    engine: str = ""

    def to_dict(self) -> dict:
        return dataclasses.asdict(self)


#: The image the Docker jail runs, pinned by digest. A tag such as
#: ``python:3.11-slim`` moves whenever the image is rebuilt, so evidence
#: produced against one build of the jail could be read as covering another.
#: This is the multi-architecture manifest that tag resolved to on 2026-12-13.
#: To move the pin: pull the tag, read its digest with ``docker image inspect
#: <tag> --format '{{index .RepoDigests 0}}'``, change this constant and re-run
#: the adversarial matrix. The readiness gate compares the two and stays closed
#: while they differ.
DOCKER_JAIL_IMAGE = "python@sha256:7032841967d07aa3353905945dc186901c89b6b319c61425f4439f677a4a8a34"

# Docker can accept --ulimit and still have a daemon/image that does not apply
# it as requested. This small stdlib-only launcher makes that an explicit
# failure before candidate code executes, rather than trusting the CLI flag.
DOCKER_LIMITS_LAUNCHER = r"""
import resource
import runpy
import sys

candidate = sys.argv[1]
expected_cpu = int(sys.argv[2])
expected_nofile = int(sys.argv[3])


def fail(message):
    print(message, file=sys.stderr)
    raise SystemExit(125)


for name, expected in (("RLIMIT_CPU", expected_cpu), ("RLIMIT_NOFILE", expected_nofile)):
    try:
        actual = resource.getrlimit(getattr(resource, name))
    except (AttributeError, OSError, ValueError) as error:
        fail("could not verify " + name + ": " + str(error))
    if actual != (expected, expected):
        fail(name + " was " + repr(actual) + ", expected " + repr((expected, expected)))

sys.argv = [candidate] + sys.argv[4:]
runpy.run_path(candidate, run_name="__main__")
"""


def _docker_engine(docker: str) -> tuple[str, str]:
    """The Docker Engine version the daemon answers with, or why it did not."""
    version = subprocess.run(
        [docker, "version", "--format", "{{.Server.Version}}"],
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    if version.returncode != 0:
        detail = (version.stderr or version.stdout).strip().splitlines()
        return "", detail[-1] if detail else "unknown error"
    return version.stdout.strip(), ""


def _docker_support() -> tuple[bool, str]:
    docker = shutil.which("docker")
    if docker is None:
        return False, "docker CLI not found on PATH"
    engine, error = _docker_engine(docker)
    if not engine:
        return False, "docker daemon unreachable: " + (error or "no version reported")
    return True, f"docker daemon {engine} reachable"


def _backend_details(name: str) -> dict[str, Any]:
    """What ``name`` runs on, recorded in every report its probe returns."""
    if name != "docker":
        return {}
    docker = shutil.which("docker")
    engine = _docker_engine(docker)[0] if docker else ""
    return {"jail_image": DOCKER_JAIL_IMAGE, "engine": engine}


def _docker_run_isolated(source: str, policy: IsolationPolicy, extra_env: dict | None) -> SandboxOutcome:
    docker = shutil.which("docker")
    if docker is None:
        raise IsolationUnavailable("docker CLI not found")
    if extra_env:
        raise IsolationUnavailable("docker backend does not support extra environment variables")
    with tempfile.TemporaryDirectory(prefix="studio-docker-") as workspace:
        root = Path(workspace)
        candidate = root / "candidate.py"
        launcher = root / "limits.py"
        candidate.write_text(source, encoding="utf-8")
        launcher.write_text(DOCKER_LIMITS_LAUNCHER, encoding="utf-8")
        command = [
            docker,
            "run",
            "--rm",
            "--network",
            "none",
            "--read-only",
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges",
            f"--memory={policy.memory_bytes}",
            f"--memory-swap={policy.memory_bytes}",
            f"--pids-limit={policy.processes}",
            "--cpus=1",
            f"--ulimit=cpu={policy.cpu_seconds}:{policy.cpu_seconds}",
            f"--ulimit=nofile={policy.open_files}:{policy.open_files}",
            "--user",
            "65534:65534",
            "--tmpfs",
            "/work:rw,noexec,nosuid,size=64m",
            "--tmpfs",
            "/tmp:rw,noexec,nosuid,size=64m",
            "-v",
            f"{candidate}:/work/candidate.py:ro",
            "-v",
            f"{launcher}:/work/limits.py:ro",
            DOCKER_JAIL_IMAGE,
            "python3",
            "-S",
            "-B",
            "/work/limits.py",
            "/work/candidate.py",
            str(policy.cpu_seconds),
            str(policy.open_files),
        ]
        result = run_capped(command, timeout=policy.wall_seconds, output_bytes=policy.output_bytes)
    if result.returncode == 125 and not result.timed_out:
        # Docker uses 125 for its own failures; the in-container verifier uses
        # the same fail-closed status when a requested rlimit is not applied.
        raise IsolationUnavailable("docker could not enforce the requested CPU/file-descriptor limits")
    return SandboxOutcome(
        backend="docker",
        returncode=result.returncode,
        stdout=result.stdout,
        stderr=result.stderr,
        duration_ms=result.duration_ms,
        truncated=result.truncated,
        jail={"interpreter": DOCKER_JAIL_IMAGE},
        network_disabled=True,
        host_fs_hidden=True,
        limits="cgroups",
        timed_out=result.timed_out,
        stdout_bytes=result.stdout_bytes,
        stderr_bytes=result.stderr_bytes,
    )


_BACKENDS: dict[str, dict[str, Callable[..., Any]]] = {
    "namespaces": {
        "support": namespace_support,
        "run": run_namespace,
    },
    "docker": {
        "support": _docker_support,
        "run": _docker_run_isolated,
    },
}


def available_backends() -> list[dict]:
    """Report every backend and whether its tooling looks present (not enforced)."""
    report = []
    for name, entry in _BACKENDS.items():
        ok, reason = entry["support"]()
        report.append({"name": name, "installed": ok, "reason": reason})
    return report


def get_backend(name: str):
    if name not in _BACKENDS:
        raise IsolationUnavailable(f"unknown backend: {name}")
    return _BACKENDS[name]


@dataclasses.dataclass(frozen=True)
class SandboxResult:
    """A sandboxed run plus the verification verdict for its boundary."""

    outcome: SandboxOutcome
    verified: bool
    findings: dict

    @property
    def ok(self) -> bool:
        return self.outcome.ok and self.verified

    def to_dict(self) -> dict:
        return {
            **self.outcome.to_dict(),
            "verified": self.verified,
            "findings": self.findings,
            "ok": self.ok,
        }


def probe(name: str, policy: IsolationPolicy = IsolationPolicy()) -> BackendReport:
    """Run :data:`PROBE_SOURCE` in ``name`` and judge the boundary from the host.

    Returns a :class:`BackendReport` whose ``available`` is true only when the
    probe executed *and* every escape attempt was contained.
    """
    policy = validate_policy(policy)
    if name not in _BACKENDS:
        return BackendReport(name=name, available=False, reason=f"unknown backend: {name}")
    entry = _BACKENDS[name]
    # Every report from here on says what the backend ran on, so that a reader
    # can tell which image and which engine the verdict belongs to.
    details = _backend_details(name)

    def report(**fields: Any) -> BackendReport:
        return BackendReport(name=name, **details, **fields)

    installed, reason = entry["support"]()
    if not installed:
        return report(available=False, reason=reason)

    with contextlib.ExitStack() as stack:
        try:
            trap = stack.enter_context(_host_trap())
        except OSError as error:
            return report(available=False, reason=f"host trap unavailable: {error}")
        try:
            outcome = entry["run"](probe_program(trap), policy, None)
        except IsolationUnavailable as error:
            return report(available=False, reason=str(error))
        except subprocess.TimeoutExpired:
            return report(available=False, reason="probe timed out")
        # The host side of the write attempt: did the marker appear out here?
        write_persisted = Path(trap["marker"]).exists()

    if outcome.timed_out:
        return report(available=False, reason="probe timed out", limits=outcome.limits)
    if outcome.returncode != 0:
        detail = (outcome.stderr or outcome.stdout).strip().splitlines()
        return report(
            available=False,
            reason="probe failed to run: " + (detail[-1][:120] if detail else "no output"),
        )

    findings = _parse_probe(outcome.stdout)
    if findings is None:
        return report(available=False, reason="probe produced no verdict marker")
    missing = [key for key in PROBE_ATTEMPTS if key not in findings]
    if missing:
        return report(
            available=False,
            reason="probe produced an incomplete verdict: missing " + ", ".join(missing),
            limits=outcome.limits,
            findings=findings,
        )
    if write_persisted:
        findings["host_write_persisted"] = "ESCAPED"
    escaped = sorted(key for key, value in findings.items() if value == "ESCAPED")
    encloses_host_fs = not any(findings.get(key) == "ESCAPED" for key in _FILESYSTEM_ATTEMPTS)
    blocks_network = not any(findings.get(key) == "ESCAPED" for key in _NETWORK_ATTEMPTS)
    if escaped:
        return report(
            available=False,
            reason="probe escaped: " + ", ".join(escaped),
            encloses_host_fs=encloses_host_fs,
            blocks_network=blocks_network,
            limits=outcome.limits,
            findings=findings,
        )
    return report(
        available=True,
        reason="probe contained every escape attempt",
        encloses_host_fs=True,
        blocks_network=True,
        limits=outcome.limits,
        findings=findings,
    )


def _parse_probe(stdout: str) -> dict | None:
    for line in reversed(stdout.splitlines()):
        if line.startswith("PROBE "):
            try:
                parsed = ast.literal_eval(line[len("PROBE ") :])
            except (SyntaxError, ValueError, TypeError):
                return None
            if not isinstance(parsed, dict) or not all(
                isinstance(key, str) and isinstance(value, str) for key, value in parsed.items()
            ):
                return None
            return parsed
    return None


def run_isolated(
    source: str,
    policy: IsolationPolicy | None = None,
    *,
    backend: str | None = None,
    extra_env: dict | None = None,
    require_probe: bool = True,
) -> SandboxResult:
    """Run ``source`` in the strongest backend that satisfies ``policy``.

    With ``require_probe`` (the default) the chosen backend is verified with a
    live hostile probe first, and a backend that fails is never used.
    """
    policy = validate_policy(policy or IsolationPolicy())
    if len(source.encode("utf-8")) > policy.source_bytes:
        raise ValueError(f"source exceeds source_bytes={policy.source_bytes}")

    candidates = [backend] if backend else list(policy.allowed_backends)
    reasons = []
    for name in candidates:
        if name not in _BACKENDS:
            reasons.append(f"{name}: unknown backend")
            continue
        if require_probe:
            report = probe(name, policy)
            if not report.available:
                reasons.append(f"{name}: {report.reason}")
                continue
        entry = _BACKENDS[name]
        installed, reason = entry["support"]()
        if not installed:
            reasons.append(f"{name}: {reason}")
            continue
        outcome = entry["run"](source, policy, extra_env)
        findings = _parse_probe(outcome.stdout) or {}
        escapes = [key for key, value in findings.items() if value == "ESCAPED"]
        verified = outcome.network_disabled and outcome.host_fs_hidden and not escapes
        return SandboxResult(outcome=outcome, verified=verified, findings=findings)
    raise IsolationUnavailable("no backend satisfied the policy: " + "; ".join(reasons))
