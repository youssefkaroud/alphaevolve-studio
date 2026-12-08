"""Isolation policy: the resource and filesystem contract for a sandbox.

The policy is data, not advice. Every field maps to an enforced kernel or
runtime mechanism in :mod:`studio_isolation.backends`, and a backend that
cannot enforce a requested field must refuse to run rather than silently
weaken the boundary.
"""

from __future__ import annotations

import dataclasses
import re
from typing import FrozenSet

#: Ceiling for any policy, regardless of what a caller asks for.
MAX_WALL_SECONDS = 300
MAX_MEMORY_BYTES = 4 * 1024 * 1024 * 1024
MAX_CPU_SECONDS = 300
MAX_PROCESSES = 512
MAX_OPEN_FILES = 4096
MAX_OUTPUT_BYTES = 8 * 1024 * 1024
MAX_SOURCE_BYTES = 1024 * 1024


class PolicyViolation(ValueError):
    """A policy field is outside the range this package is willing to enforce."""


@dataclasses.dataclass(frozen=True)
class IsolationPolicy:
    """What a sandboxed program may consume, and what it may touch."""

    #: Hard wall-clock limit for the whole run, enforced by the parent.
    wall_seconds: int = 30
    #: Address-space cap in bytes (``RLIMIT_AS``).
    memory_bytes: int = 512 * 1024 * 1024
    #: CPU seconds (``RLIMIT_CPU``); backstop for a blocked-in-wait wall timeout.
    cpu_seconds: int = 20
    #: Max processes/threads for the sandboxed tree (``RLIMIT_NPROC``).
    processes: int = 32
    #: Max open file descriptors (``RLIMIT_NOFILE``).
    open_files: int = 64
    #: Max bytes of combined stdout/stderr kept by the parent.
    output_bytes: int = 256 * 1024
    #: Max bytes of candidate source accepted for writing into the jail.
    source_bytes: int = 256 * 1024
    #: Whether a real network namespace (or ``--network none``) is required.
    #: A backend that cannot disable networking must refuse the run.
    require_network_disabled: bool = True
    #: Whether the host filesystem must be absent from the jail view.
    require_host_fs_hidden: bool = True
    #: Extra environment variable names that must never be visible inside.
    deny_env_names: FrozenSet[str] = dataclasses.field(default_factory=frozenset)
    #: Backends allowed to satisfy this policy, strongest first.
    allowed_backends: tuple[str, ...] = ("namespaces", "docker")

    def to_dict(self) -> dict:
        data = dataclasses.asdict(self)
        data["deny_env_names"] = sorted(self.deny_env_names)
        return data


DEFAULT_POLICY = IsolationPolicy()

_NON_NEGATIVE_INT_FIELDS = (
    "wall_seconds",
    "memory_bytes",
    "cpu_seconds",
    "processes",
    "open_files",
    "output_bytes",
    "source_bytes",
)


def validate_policy(policy: IsolationPolicy) -> IsolationPolicy:
    """Reject a policy that asks for more than the platform ceiling allows."""
    if not isinstance(policy, IsolationPolicy):
        raise PolicyViolation("policy must be an IsolationPolicy")
    ceilings = {
        "wall_seconds": MAX_WALL_SECONDS,
        "memory_bytes": MAX_MEMORY_BYTES,
        "cpu_seconds": MAX_CPU_SECONDS,
        "processes": MAX_PROCESSES,
        "open_files": MAX_OPEN_FILES,
        "output_bytes": MAX_OUTPUT_BYTES,
        "source_bytes": MAX_SOURCE_BYTES,
    }
    for field in _NON_NEGATIVE_INT_FIELDS:
        value = getattr(policy, field)
        if not isinstance(value, int) or isinstance(value, bool):
            raise PolicyViolation(f"{field} must be an integer")
        if value <= 0:
            raise PolicyViolation(f"{field} must be positive")
        ceiling = ceilings[field]
        if value > ceiling:
            raise PolicyViolation(f"{field}={value} exceeds the platform ceiling {ceiling}")
    if policy.cpu_seconds > policy.wall_seconds + 5:
        # CPU limit is a backstop; it must not be the looser of the two.
        raise PolicyViolation("cpu_seconds must not exceed wall_seconds + 5")
    if not policy.allowed_backends:
        raise PolicyViolation("at least one backend must be allowed")
    unknown = [name for name in policy.allowed_backends if name not in BACKEND_NAMES]
    if unknown:
        raise PolicyViolation(f"unknown backend(s): {', '.join(sorted(unknown))}")
    for name in policy.deny_env_names:
        if not isinstance(name, str) or not _ENV_NAME.fullmatch(name):
            raise PolicyViolation(f"invalid environment variable name: {name!r}")
    return policy


BACKEND_NAMES = ("namespaces", "docker")

_ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
