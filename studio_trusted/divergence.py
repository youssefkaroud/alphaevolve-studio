"""Compare every in-container score claim with the controller's own score.

The upstream evaluator runs the candidate's ``evaluate()`` inside a container
and returns its ``scores_to_maximize``. The candidate's own code produced that
number, so it is a claim. This module wraps the evaluator so that the
controller recomputes the score from the same candidate source and compares the
two numbers, for the seed and for every evolved candidate.

Modes:

``report``
    Record every comparison. The evaluator's return value is not changed.

``enforce``
    Reject a candidate whose claim is suspicious, or whose score the controller
    cannot confirm. Rejection raises the evaluator's own execution error, so
    upstream's step loop logs it and never registers the program; a divergent
    seed aborts the run because upstream does not catch that call.

The comparison itself is
:func:`studio_trusted.runner_bridge.compare_with_in_container`; this module adds
the wiring, the record and the refusal.

Limits of the recomputation, both enforced rather than assumed:

* It runs in Studio's isolation sandbox with the standard library only. A task
  whose candidate needs third-party packages cannot be confirmed.
* It runs within the platform ceiling
  :data:`studio_isolation.policy.MAX_WALL_SECONDS`. A candidate that needs more
  wall time in the trusted path than that is rejected by ``enforce``.

A candidate that is not deterministic can also be rejected: the container and
the sandbox are separate runs, so a claim the candidate does not reproduce is
treated exactly like a forged one.
"""

from __future__ import annotations

import dataclasses
import functools
import hashlib
import json
import os
import re
import sys
import threading
from collections.abc import Mapping
from pathlib import Path
from typing import Any, cast

from studio_isolation import IsolationPolicy
from studio_isolation.policy import (
    MAX_CPU_SECONDS,
    MAX_MEMORY_BYTES,
    MAX_OUTPUT_BYTES,
    MAX_SOURCE_BYTES,
    MAX_WALL_SECONDS,
)
from studio_trusted.runner_bridge import (
    compare_with_in_container,
    load_task_setup,
    score_candidate_source,
    summarise,
)

#: Marker that prevents a second wrap of the same evaluator class.
_GUARD_MARKER = "__studio_divergence_guard__"

_MEMORY = re.compile(r"(\d+(?:\.\d+)?)([kmg])", re.IGNORECASE)


class DivergenceGuardError(RuntimeError):
    """The guard cannot be installed or configured."""


@dataclasses.dataclass(frozen=True)
class GuardConfig:
    """How the guard behaves for one run."""

    mode: str
    task_dir: Path
    task_name: str
    report_path: Path | None = None
    #: Wall and CPU limit for the controller's recomputation.
    wall_seconds: int = MAX_WALL_SECONDS
    #: Address-space cap for the controller's recomputation.
    memory_bytes: int = 512 * 1024 * 1024
    #: Whether a hostile probe must verify the sandbox before each recomputation.
    probe: bool = True

    def __post_init__(self) -> None:
        if self.mode not in ("report", "enforce"):
            raise DivergenceGuardError(f"unknown guard mode: {self.mode!r}")

    @classmethod
    def from_mapping(cls, payload: Mapping[str, Any]) -> GuardConfig:
        return cls(
            mode=str(payload["mode"]),
            task_dir=Path(str(payload["taskDir"])),
            task_name=str(payload["taskName"]),
            report_path=(
                Path(str(payload["reportPath"])) if payload.get("reportPath") else None
            ),
            wall_seconds=int(payload.get("wallSeconds", MAX_WALL_SECONDS)),
            memory_bytes=int(payload.get("memoryBytes", 512 * 1024 * 1024)),
            probe=bool(payload.get("probe", True)),
        )

    def policy(self) -> IsolationPolicy:
        """The sandbox policy for the recomputation, clamped to the ceilings."""
        seconds = max(1, min(int(self.wall_seconds), MAX_WALL_SECONDS))
        return IsolationPolicy(
            wall_seconds=seconds,
            cpu_seconds=min(seconds, MAX_CPU_SECONDS),
            memory_bytes=max(1, min(int(self.memory_bytes), MAX_MEMORY_BYTES)),
            output_bytes=MAX_OUTPUT_BYTES,
            source_bytes=MAX_SOURCE_BYTES,
        )


def parse_memory_limit(text: str) -> int:
    """Convert a Docker-style limit such as ``512m`` or ``4g`` to bytes."""
    match = _MEMORY.fullmatch(text.strip())
    if match is None:
        raise ValueError(f"memory limit must look like 512m or 4g: {text!r}")
    scale = {"k": 1024, "m": 1024**2, "g": 1024**3}[match.group(2).lower()]
    return int(float(match.group(1)) * scale)


@functools.cache
def _setup_for(task_dir: str):
    return load_task_setup(task_dir)


@functools.cache
def _task_sha256(task_dir: str) -> str:
    program = Path(task_dir) / "program.py"
    data = program.read_bytes() if program.is_file() else b""
    return hashlib.sha256(data).hexdigest()


def verify_claim(
    code: str,
    claimed_scores: Any,
    config: GuardConfig,
) -> dict:
    """Recompute the controller score for ``code`` and compare it with the claim.

    The returned record is JSON-serialisable and is what the run log and the
    report file show. ``rejected`` is true only in ``enforce`` mode.
    """
    setup = _setup_for(str(config.task_dir))
    trusted = score_candidate_source(
        code,
        task_name=config.task_name,
        task_sha256=_task_sha256(str(config.task_dir)),
        setup=setup,
        policy=config.policy(),
        require_probe=config.probe,
    )
    comparable = isinstance(claimed_scores, Mapping)
    comparison = compare_with_in_container(trusted, claimed_scores if comparable else None)

    reason: str | None = None
    if not comparable:
        reason = "the evaluator returned a claim that is not a mapping of metrics"
    elif comparison["suspicious"]:
        claimed = comparison["inContainerScores"].get(trusted.primary_metric)
        reason = (
            f"in-container {trusted.primary_metric}={claimed} exceeds the controller "
            f"score {trusted.primary_value}"
        )
    elif not trusted.feasible:
        reason = "the controller could not confirm the score: " + (
            trusted.failure or "the solution is infeasible"
        )
    rejected = config.mode == "enforce" and reason is not None
    return {
        "task": config.task_name,
        "mode": config.mode,
        "candidateSha256": trusted.provenance.get("candidateSha256"),
        "claimed": dict(claimed_scores) if comparable else claimed_scores,
        "controller": {
            "feasible": trusted.feasible,
            "primaryMetric": trusted.primary_metric,
            "primaryValue": trusted.primary_value,
            "metrics": {key: float(value) for key, value in trusted.metrics.items()},
            "violations": list(trusted.violations),
            "failure": trusted.failure,
            "provenance": dict(trusted.provenance),
        },
        "divergence": comparison["divergence"],
        "suspicious": bool(comparison["suspicious"]),
        "rejected": rejected,
        "reason": reason,
        "summary": summarise(trusted, comparison),
    }


def _append_report(path: Path, record: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(record, sort_keys=True, default=str) + "\n"
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
    try:
        os.write(descriptor, line.encode("utf-8"))
    finally:
        os.close(descriptor)


def read_report(path: str | Path) -> list[dict]:
    """Read a JSON Lines divergence report; a malformed line is an error."""
    records = []
    text = Path(path).read_text(encoding="utf-8")
    for number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            records.append(json.loads(line))
        except json.JSONDecodeError as error:
            raise DivergenceGuardError(f"{path}:{number} is not valid JSON: {error}") from error
    return records


def install_guard(evaluator_cls: type, config: GuardConfig | Mapping[str, Any], error_cls: type) -> type:
    """Wrap ``evaluator_cls.run`` so each claim is compared with the controller.

    ``error_cls`` is the evaluator's own execution error, so a rejection is
    handled by upstream's step loop exactly like a failed container run.
    """
    if isinstance(config, Mapping):
        config = GuardConfig.from_mapping(config)
    if getattr(evaluator_cls, _GUARD_MARKER, None) is not None:
        return evaluator_cls
    original = getattr(evaluator_cls, "run", None)
    if not callable(original):
        raise DivergenceGuardError(f"{evaluator_cls.__name__} has no run() method to guard")

    lock = threading.Lock()
    rejection_cls = type(
        "StudioDivergenceRejection",
        (error_cls,),
        {"__doc__": "A candidate whose in-container claim the controller did not confirm."},
    )

    def run(self, code, parent_output=None):
        outcome = original(self, code, parent_output)
        try:
            scores, artifacts = outcome
        except (TypeError, ValueError) as error:
            raise rejection_cls(
                "divergence guard: the evaluator returned an unexpected result shape"
            ) from error
        record = verify_claim(code, scores, config)
        with lock:
            print(
                f"Trusted scoring ({config.mode}): {record['summary']}"
                + (f"; REJECTED: {record['reason']}" if record["rejected"] else ""),
                file=sys.stderr,
                flush=True,
            )
            if config.report_path is not None:
                try:
                    _append_report(config.report_path, record)
                except OSError as error:
                    print(
                        f"Trusted scoring: could not write {config.report_path}: {error}",
                        file=sys.stderr,
                        flush=True,
                    )
        if record["rejected"]:
            raise rejection_cls(f"divergence guard rejected the candidate: {record['reason']}")
        return scores, artifacts

    run.__name__ = "run"
    run.__doc__ = "Run the evaluator, then compare its claim with the controller score."
    cast(Any, run).__wrapped__ = original
    setattr(evaluator_cls, "run", run)
    setattr(evaluator_cls, "StudioDivergenceRejection", rejection_cls)
    setattr(evaluator_cls, _GUARD_MARKER, config)
    return evaluator_cls
