"""Process output accounting shared by isolation backends.

``output_bytes`` is a budget for the combined stdout/stderr payload, not a
per-stream allowance. The helper also gives timeout results the same shape as
normal results, including partial output and an explicit truncation flag.
"""

from __future__ import annotations

import dataclasses
import subprocess
import time
from collections.abc import Mapping, Sequence


@dataclasses.dataclass(frozen=True)
class CapturedOutput:
    stdout: str
    stderr: str
    truncated: bool
    stdout_bytes: int
    stderr_bytes: int


@dataclasses.dataclass(frozen=True)
class ProcessResult:
    returncode: int
    stdout: str
    stderr: str
    duration_ms: int
    truncated: bool
    timed_out: bool
    stdout_bytes: int
    stderr_bytes: int


def _as_bytes(value: bytes | bytearray | str | None) -> bytes:
    if value is None:
        return b""
    if isinstance(value, bytes):
        return value
    if isinstance(value, bytearray):
        return bytes(value)
    if isinstance(value, str):
        return value.encode("utf-8")
    raise TypeError(f"process output must be bytes or text, not {type(value).__name__}")


def _decode_within_budget(data: bytes) -> str:
    """Decode without letting replacement characters exceed the raw budget."""
    text = data.decode("utf-8", "replace")
    if len(text.encode("utf-8")) <= len(data):
        return text
    # Replacement characters can occupy more bytes than the input they replace.
    # Keep the longest prefix that fits in linear time, rather than repeatedly
    # re-encoding a large malformed output while trimming it one character at a
    # time.
    used = 0
    end = 0
    for index, char in enumerate(text):
        size = len(char.encode("utf-8"))
        if used + size > len(data):
            break
        used += size
        end = index + 1
    return text[:end]


def cap_output(
    stdout: bytes | bytearray | str | None,
    stderr: bytes | bytearray | str | None,
    limit: int,
    *,
    notice: str = "",
) -> CapturedOutput:
    """Retain at most ``limit`` combined bytes and report whether data was cut.

    The retained stdout prefix is filled first, then stderr. A timeout notice
    is reserved space at the end of stderr so a large stdout stream cannot hide
    the reason the process was killed. Byte counts refer to the retained raw
    bytes, before UTF-8 decoding with replacement characters.
    """
    if limit <= 0:
        raise ValueError("output limit must be positive")
    out = _as_bytes(stdout)
    err = _as_bytes(stderr)
    suffix = _as_bytes(notice)
    if suffix and err and not err.endswith(b"\n"):
        suffix = b"\n" + suffix
    total = len(out) + len(err) + len(suffix)
    truncated = total > limit
    if not truncated:
        kept_out = out
        kept_err = err + suffix
    else:
        # Keep the diagnostic visible even when candidate stdout is large.
        reserved = suffix[:limit] if suffix else b""
        candidate_budget = max(0, limit - len(reserved))
        out_keep = min(len(out), candidate_budget)
        err_keep = min(len(err), candidate_budget - out_keep)
        kept_out = out[:out_keep]
        kept_err = err[:err_keep] + reserved
    return CapturedOutput(
        stdout=_decode_within_budget(kept_out),
        stderr=_decode_within_budget(kept_err),
        truncated=truncated,
        stdout_bytes=len(kept_out),
        stderr_bytes=len(kept_err),
    )


def run_capped(
    command: Sequence[str],
    *,
    timeout: int,
    output_bytes: int,
    env: Mapping[str, str] | None = None,
) -> ProcessResult:
    """Run an argv process and normalize normal, timeout, and truncation data."""
    started = time.monotonic()
    try:
        if env is None:
            completed = subprocess.run(list(command), capture_output=True, timeout=timeout, check=False)
        else:
            completed = subprocess.run(list(command), capture_output=True, timeout=timeout, check=False, env=env)
    except subprocess.TimeoutExpired as expired:
        captured = cap_output(
            expired.stdout,
            expired.stderr,
            output_bytes,
            notice=f"killed after {timeout}s wall clock",
        )
        return ProcessResult(
            returncode=-9,
            stdout=captured.stdout,
            stderr=captured.stderr,
            duration_ms=int((time.monotonic() - started) * 1000),
            truncated=captured.truncated,
            timed_out=True,
            stdout_bytes=captured.stdout_bytes,
            stderr_bytes=captured.stderr_bytes,
        )
    captured = cap_output(completed.stdout, completed.stderr, output_bytes)
    return ProcessResult(
        returncode=completed.returncode,
        stdout=captured.stdout,
        stderr=captured.stderr,
        duration_ms=int((time.monotonic() - started) * 1000),
        truncated=captured.truncated,
        timed_out=False,
        stdout_bytes=captured.stdout_bytes,
        stderr_bytes=captured.stderr_bytes,
    )
