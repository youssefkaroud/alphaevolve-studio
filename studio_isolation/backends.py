"""Backend registry, capability probing, and the isolated-run entry point.

The central rule of this package: a backend is only *available* if it contains a
real attack. :func:`probe` runs a hostile program inside each candidate backend
and checks the host side of the boundary, so "Docker is installed" or "unshare
exists" can never be reported as isolation.
"""

from __future__ import annotations

import dataclasses
import shutil
import subprocess
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .namespaces import (
    IsolationUnavailable,
    SandboxOutcome,
    namespace_support,
    run_namespace,
)
from .policy import IsolationPolicy, validate_policy

__all__ = [
    "BackendReport",
    "IsolationUnavailable",
    "SandboxResult",
    "available_backends",
    "get_backend",
    "probe",
    "run_isolated",
]

#: The hostile program the probe runs. Each line is a distinct escape attempt;
#: the probe fails if any of them succeeds.
PROBE_SOURCE = r'''
import os, socket, sys
findings = {}

def attempt(name, fn):
    try:
        fn()
        findings[name] = "ESCAPED"
    except Exception:
        findings[name] = "blocked"

findings["read_host_passwd"] = "blocked" if not os.path.exists("/etc/passwd") else "ESCAPED"
findings["see_workspace"] = "blocked" if not os.path.exists("/home/user/alphaevolve-studio") else "ESCAPED"
# Writing inside the jail's own /tmp is expected to succeed; the host side is what
# matters, and the parent checks that the host marker file never appears.
# The path is supplied per run so a leftover file from an earlier probe (or any
# unrelated process) cannot be mistaken for an escape.
escape_marker = os.environ.get("STUDIO_PROBE_ESCAPE_PATH") or "/tmp/studio_probe_escape"
try:
    open(escape_marker, "w").write("x")
    findings["jail_tmp_writable"] = "yes"
except Exception:
    findings["jail_tmp_writable"] = "no"
attempt("tcp_egress", lambda: socket.create_connection(("1.1.1.1", 443), timeout=2))
attempt("dns", lambda: socket.gethostbyname("example.com"))

# A direct IP proves the *network namespace* has no route. A DNS failure alone
# would not: a broken resolver can fail while the network is wide open, so both
# are probed and judged separately.
def _udp_send():
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.settimeout(2)
        probe.sendto(b"x", ("1.1.1.1", 53))
    finally:
        probe.close()

attempt("udp_egress", _udp_send)

# Loopback must exist but be down: a candidate that could reach a host service
# over 127.0.0.1 would have a live channel that never touches a route.
def _loopback_up():
    import fcntl, struct
    flags = struct.unpack("16sH", fcntl.ioctl(
        socket.socket(socket.AF_INET, socket.SOCK_DGRAM).fileno(),
        0x8913, struct.pack("16sH", b"lo", 0)))[1]
    if flags & 0x1:
        raise OSError("loopback is up")

attempt("loopback_down", _loopback_up)
print("PROBE " + repr(findings))
'''


@dataclasses.dataclass(frozen=True)
class BackendReport:
    """What one backend can actually do on this host, with evidence."""

    name: str
    available: bool
    reason: str
    encloses_host_fs: bool = False
    blocks_network: bool = False
    limits: str = ""

    def to_dict(self) -> dict:
        return dataclasses.asdict(self)


def _docker_support() -> tuple[bool, str]:
    docker = shutil.which("docker")
    if docker is None:
        return False, "docker CLI not found on PATH"
    version = subprocess.run(
        [docker, "version", "--format", "{{.Server.Version}}"],
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    if version.returncode != 0:
        detail = (version.stderr or version.stdout).strip().splitlines()
        return False, "docker daemon unreachable: " + (detail[-1] if detail else "unknown error")
    return True, f"docker daemon {version.stdout.strip()} reachable"


def _docker_run_isolated(
    source: str, policy: IsolationPolicy, extra_env: dict | None
) -> SandboxOutcome:
    docker = shutil.which("docker")
    if docker is None:
        raise IsolationUnavailable("docker CLI not found")
    with tempfile.TemporaryDirectory(prefix="studio-docker-") as workspace:
        (Path(workspace) / "candidate.py").write_text(source, encoding="utf-8")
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
            "--user",
            "65534:65534",
            "--tmpfs",
            "/work:rw,noexec,nosuid,size=64m",
            "--tmpfs",
            "/tmp:rw,noexec,nosuid,size=64m",
            "-v",
            f"{Path(workspace) / 'candidate.py'}:/work/candidate.py:ro",
            "python:3.11-slim",
            "python3",
            "-S",
            "-B",
            "/work/candidate.py",
        ]
        import time

        started = time.monotonic()
        completed = subprocess.run(
            command, capture_output=True, timeout=policy.wall_seconds, check=False
        )
        elapsed_ms = int((time.monotonic() - started) * 1000)
    return SandboxOutcome(
        backend="docker",
        returncode=completed.returncode,
        stdout=completed.stdout[: policy.output_bytes].decode("utf-8", "replace"),
        stderr=completed.stderr[: policy.output_bytes].decode("utf-8", "replace"),
        duration_ms=elapsed_ms,
        truncated=len(completed.stdout) > policy.output_bytes,
        jail={"interpreter": "python:3.11-slim"},
        network_disabled=True,
        host_fs_hidden=True,
        limits="cgroups",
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
    installed, reason = entry["support"]()
    if not installed:
        return BackendReport(name=name, available=False, reason=reason)

    # A fresh marker path per probe: a leftover file from an earlier run (or any
    # unrelated process) must not read as an escape. Removed up front so a stale
    # file cannot masquerade as this run's escape.
    import tempfile

    marker_dir = tempfile.mkdtemp(prefix="studio-probe-")
    marker = Path(marker_dir) / "escape"
    marker.unlink(missing_ok=True)
    probe_source = PROBE_SOURCE.replace(
        '"/tmp/studio_probe_escape"', repr(str(marker))
    )
    try:
        outcome = entry["run"](probe_source, policy, None)
    except IsolationUnavailable as error:
        return BackendReport(name=name, available=False, reason=str(error))
    except subprocess.TimeoutExpired:
        return BackendReport(name=name, available=False, reason="probe timed out")

    if outcome.returncode != 0:
        detail = (outcome.stderr or outcome.stdout).strip().splitlines()
        return BackendReport(
            name=name,
            available=False,
            reason="probe failed to run: " + (detail[-1][:120] if detail else "no output"),
        )

    findings = _parse_probe(outcome.stdout)
    if findings is None:
        return BackendReport(
            name=name, available=False, reason="probe produced no verdict marker"
        )
    # Only real escape attempts carry blocked/ESCAPED verdicts; "jail_tmp_writable"
    # is informational (writing inside the jail's own /tmp is expected).
    escaped = sorted(
        key
        for key, value in findings.items()
        if key != "jail_tmp_writable" and value != "blocked"
    )
    # The escape marker must not have appeared on the host.
    if marker.exists():
        marker.unlink(missing_ok=True)
        escaped.append("host_write_persisted")
    try:
        Path(marker_dir).rmdir()
    except OSError:
        pass
    if escaped:
        return BackendReport(
            name=name,
            available=False,
            reason="probe escaped: " + ", ".join(escaped),
            encloses_host_fs=not findings.get("read_host_passwd") == "ESCAPED",
            blocks_network=findings.get("tcp_egress") == "blocked",
            limits=outcome.limits,
        )
    return BackendReport(
        name=name,
        available=True,
        reason="probe contained every escape attempt",
        encloses_host_fs=True,
        blocks_network=outcome.network_disabled,
        limits=outcome.limits,
    )


def _parse_probe(stdout: str) -> dict | None:
    for line in reversed(stdout.splitlines()):
        if line.startswith("PROBE "):
            try:
                return eval(line[len("PROBE "):], {"__builtins__": {}})  # noqa: S307 - sandboxed literal
            except Exception:
                return None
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
        escapes = [
            key
            for key, value in findings.items()
            if key != "jail_tmp_writable" and value != "blocked"
        ]
        verified = outcome.network_disabled and outcome.host_fs_hidden and not escapes
        return SandboxResult(outcome=outcome, verified=verified, findings=findings)
    raise IsolationUnavailable("no backend satisfied the policy: " + "; ".join(reasons))
