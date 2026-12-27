"""End-to-end trusted evaluation: sandbox the candidate, then rescore host-side.

This is the pipeline that makes gate 1 (``trusted-scoring``) satisfiable:
compile-free static checks, an isolated run, a strict data parse, and a
controller-side rescore, with every stage's hash bound into the result.

The order matters and is not negotiable:

``prepare → sandbox run → parse_solution → scorer.score → bind provenance``

No stage may skip the next one. In particular the score is never taken from
sandbox output and never influenced by sandbox success/failure beyond
``feasible: false``.
"""

from __future__ import annotations

import dataclasses
import hashlib
from collections.abc import Mapping
from typing import Any

from studio_isolation import IsolationPolicy, SandboxResult, run_isolated

from .contract import (
    CandidateDataError,
    ScorerProtocol,
    SolutionEnvelope,
    parse_solution,
)


class TrustedEvaluationError(RuntimeError):
    """The evaluation could not be completed for a non-candidate reason."""


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _sha256_json(payload: Any) -> str:
    import json

    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return _sha256_text(canonical)


@dataclasses.dataclass(frozen=True)
class TrustedEvaluation:
    """The full record of one trusted evaluation."""

    feasible: bool
    metrics: Mapping[str, float]
    primary_metric: str
    violations: tuple[str, ...]
    solution: SolutionEnvelope | None
    sandbox: SandboxResult | None
    provenance: Mapping[str, str]
    failure: str | None = None

    @property
    def primary_value(self) -> float | None:
        if not self.feasible or self.primary_metric not in self.metrics:
            return None
        return self.metrics[self.primary_metric]

    def to_dict(self) -> dict:
        return {
            "feasible": self.feasible,
            "primaryMetric": self.primary_metric,
            "primaryValue": self.primary_value,
            "metrics": {key: float(value) for key, value in self.metrics.items()},
            "violations": list(self.violations),
            "solution": self.solution.to_dict() if self.solution else None,
            "sandbox": self.sandbox.to_dict() if self.sandbox else None,
            "provenance": dict(self.provenance),
            "failure": self.failure,
        }


def evaluate_candidate(
    source: str,
    *,
    task_name: str,
    task_sha256: str,
    scorer: ScorerProtocol,
    scorer_source: str,
    policy: IsolationPolicy | None = None,
    seed: int | None = None,
    backend: str | None = None,
    require_probe: bool = True,
) -> TrustedEvaluation:
    """Run ``source`` isolated and score it with the task-owned ``scorer``.

    ``scorer_source`` is the source text of the scorer implementation; it is
    hashed so a score can be tied to the exact scoring code that produced it.
    """
    if not isinstance(scorer, ScorerProtocol):
        raise TrustedEvaluationError("scorer must provide name, primary_metric, and score(solution)")
    if not scorer_source or not scorer_source.strip():
        raise TrustedEvaluationError("scorer_source is required for provenance")

    provenance = {
        "candidateSha256": _sha256_text(source),
        "scorerName": scorer.name,
        "scorerSha256": _sha256_text(scorer_source),
        "taskName": task_name,
        "taskSha256": task_sha256,
        "policy": _sha256_json((policy or IsolationPolicy()).to_dict()),
    }
    if seed is not None:
        provenance["seed"] = str(int(seed))

    # Stage 1: run the candidate in isolation. A sandbox failure is not a score
    # of zero; it is an infeasible evaluation with a recorded reason.
    try:
        sandbox = run_isolated(
            source,
            policy,
            backend=backend,
            require_probe=require_probe,
        )
    except Exception as error:  # noqa: BLE001 - boundary: report, never crash upward
        return TrustedEvaluation(
            feasible=False,
            metrics={},
            primary_metric=scorer.primary_metric,
            violations=(),
            solution=None,
            sandbox=None,
            provenance=provenance,
            failure=f"sandbox unavailable: {type(error).__name__}: {error}",
        )

    if not sandbox.verified:
        return TrustedEvaluation(
            feasible=False,
            metrics={},
            primary_metric=scorer.primary_metric,
            violations=(),
            solution=None,
            sandbox=sandbox,
            provenance=provenance,
            failure="isolation boundary was not verified; refusing to score",
        )

    if sandbox.outcome.timed_out:
        return TrustedEvaluation(
            feasible=False,
            metrics={},
            primary_metric=scorer.primary_metric,
            violations=("candidate exceeded its resource limit",),
            solution=None,
            sandbox=sandbox,
            provenance=provenance,
            failure="candidate killed by sandbox limits",
        )

    if sandbox.outcome.truncated:
        return TrustedEvaluation(
            feasible=False,
            metrics={},
            primary_metric=scorer.primary_metric,
            violations=("candidate output exceeded its limit",),
            solution=None,
            sandbox=sandbox,
            provenance=provenance,
            failure="candidate output was truncated; refusing to score",
        )

    if sandbox.outcome.returncode != 0:
        detail = (sandbox.outcome.stderr or sandbox.outcome.stdout).strip().splitlines()
        return TrustedEvaluation(
            feasible=False,
            metrics={},
            primary_metric=scorer.primary_metric,
            violations=("candidate exited non-zero",),
            solution=None,
            sandbox=sandbox,
            provenance=provenance,
            failure="candidate exited non-zero" + (f": {detail[-1][:200]}" if detail else ""),
        )

    # Stage 2: strict parse. Malformed output is infeasible, not a score.
    try:
        solution = parse_solution(sandbox.outcome.stdout)
    except CandidateDataError as error:
        return TrustedEvaluation(
            feasible=False,
            metrics={},
            primary_metric=scorer.primary_metric,
            violations=(),
            solution=None,
            sandbox=sandbox,
            provenance=provenance,
            failure=f"invalid candidate data: {error}",
        )

    provenance = {**provenance, "solutionSha256": solution.raw_sha256}

    # Stage 3: the trusted scorer recomputes metrics in this process.
    try:
        metrics, violations = scorer.score(solution.solution)
    except CandidateDataError as error:
        return TrustedEvaluation(
            feasible=False,
            metrics={},
            primary_metric=scorer.primary_metric,
            violations=(str(error),),
            solution=solution,
            sandbox=sandbox,
            provenance=provenance,
            failure=f"solution rejected by scorer: {error}",
        )
    except Exception as error:  # noqa: BLE001 - scorer bug, report not crash
        return TrustedEvaluation(
            feasible=False,
            metrics={},
            primary_metric=scorer.primary_metric,
            violations=(),
            solution=solution,
            sandbox=sandbox,
            provenance=provenance,
            failure=f"scorer raised {type(error).__name__}: {error}",
        )

    metrics = _validate_metrics(metrics, scorer.primary_metric)
    feasible = not violations
    return TrustedEvaluation(
        feasible=feasible,
        metrics=metrics,
        primary_metric=scorer.primary_metric,
        violations=tuple(violations),
        solution=solution,
        sandbox=sandbox,
        provenance=provenance,
    )


def _validate_metrics(metrics: Mapping[str, float], primary: str) -> dict:
    """Every metric must be a finite float and the primary must be present."""
    import math

    if not isinstance(metrics, Mapping) or not metrics:
        raise TrustedEvaluationError("scorer returned no metrics")
    cleaned = {}
    for key, value in metrics.items():
        if not isinstance(key, str) or not key:
            raise TrustedEvaluationError(f"invalid metric name: {key!r}")
        try:
            number = float(value)
        except (TypeError, ValueError) as error:
            raise TrustedEvaluationError(f"metric {key!r} is not numeric") from error
        if not math.isfinite(number):
            raise TrustedEvaluationError(f"metric {key!r} is not finite")
        cleaned[key] = number
    if primary not in cleaned:
        raise TrustedEvaluationError(f"scorer did not return its primary metric {primary!r}")
    return cleaned
