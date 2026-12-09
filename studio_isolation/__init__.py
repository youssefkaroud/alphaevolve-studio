"""Candidate-code isolation sandboxes.

Studio's default position is that candidate programs are untrusted. This package
supports several isolation backends, each of which must prove it actually
contains a hostile program before it may be reported as available.

Backends, strongest first:

``namespaces``
    Unprivileged user/PID/mount/UTS/IPC/network namespaces plus a tmpfs chroot
    jail, ``prlimit`` resource caps, and ``PR_SET_NO_NEW_PRIVS``. Requires
    unprivileged user namespaces; needs no daemon and no root.

``docker``
    A separate container with ``--network none``, read-only root, dropped
    capabilities, and memory/PID caps. Requires a running Docker daemon.

The backends are probed with real attacks (:func:`probe`), never assumed. A
backend that cannot contain the probe is reported as unavailable with the
reason, so a caller can never mistake "installed" for "isolating".
"""

from __future__ import annotations

from .backends import (
    BackendReport,
    IsolationUnavailable,
    SandboxResult,
    available_backends,
    get_backend,
    probe,
    run_isolated,
)
from .policy import (
    DEFAULT_POLICY,
    IsolationPolicy,
    PolicyViolation,
    validate_policy,
)

__all__ = [
    "BackendReport",
    "DEFAULT_POLICY",
    "IsolationPolicy",
    "IsolationUnavailable",
    "PolicyViolation",
    "SandboxResult",
    "available_backends",
    "get_backend",
    "probe",
    "run_isolated",
    "validate_policy",
]
