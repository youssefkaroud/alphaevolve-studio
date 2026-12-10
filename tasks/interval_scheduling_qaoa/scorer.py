"""Controller-side trusted scorer for the interval-scheduling task.

This file runs on the **host**, in the Studio controller process, and is never
copied into the container the candidate runs in. It exists so the score for this
task is computed by code the candidate cannot import, monkeypatch, or even see.

Contrast with the in-container ``evaluate()`` in ``program.py``: that function
runs in the same process as candidate code, so a candidate can rebind
``_optimal_value``/``_schedule_value`` and report a perfect score for a bad
solution (demonstrated in ``tests/test_trusted_wiring.py``). This module is the
authority for the same metric and reads nothing but the candidate's *data*.

The instance here is the one in ``program.py``: eight half-open intervals with
values, whose exact optimum is computed by the dynamic program below.
"""

from __future__ import annotations

import bisect
import dataclasses
from collections.abc import Mapping
from typing import Any

from studio_trusted.contract import CandidateDataError

#: (start, end, value) — must stay in sync with tasks/interval_scheduling_qaoa/program.py.
JOBS: tuple[tuple[int, int, float], ...] = (
    (0, 3, 5),
    (1, 4, 6),
    (3, 5, 4),
    (4, 7, 9),
    (5, 8, 7),
    (7, 9, 3),
    (8, 10, 4),
    (9, 11, 5),
)


def optimal_value(jobs: tuple[tuple[int, int, float], ...] = JOBS) -> float:
    """Exact weighted-interval-scheduling optimum (O(n log n) DP).

    Computed here rather than read from anything the candidate produced.
    """
    ordered = sorted(jobs, key=lambda job: (job[1], job[0], job[2]))
    end_times = [job[1] for job in ordered]
    best = [0.0] * (len(ordered) + 1)
    for index, (start, _end, value) in enumerate(ordered):
        compatible = bisect.bisect_right(end_times, start, 0, index)
        best[index + 1] = max(best[index], value + best[compatible])
    return float(best[-1])


@dataclasses.dataclass(frozen=True)
class IntervalSchedulingTaskScorer:
    """Trusted scorer bound to one task instance.

    ``primary_metric`` matches the task's declared ``main_metric_name`` so the
    controller score is directly comparable with the upstream contract.
    """

    jobs: tuple[tuple[int, int, float], ...] = JOBS
    name: str = "interval-scheduling-task-scorer-v1"
    primary_metric: str = "schedule_quality"

    def score(
        self, solution: Mapping[str, Any]
    ) -> tuple[Mapping[str, float], tuple[str, ...]]:
        selected = solution.get("selected")
        if selected is None:
            raise CandidateDataError("solution must contain a 'selected' array")
        if not isinstance(selected, list):
            raise CandidateDataError("'selected' must be an array of job indices")
        if not selected:
            raise CandidateDataError("'selected' must contain at least one job index")
        if len(selected) > len(self.jobs):
            raise CandidateDataError(f"'selected' has more than {len(self.jobs)} entries")

        indices: list[int] = []
        for entry in selected:
            if isinstance(entry, bool) or not isinstance(entry, int):
                raise CandidateDataError(
                    f"job index must be an integer, got {type(entry).__name__}"
                )
            if entry < 0 or entry >= len(self.jobs):
                raise CandidateDataError(
                    f"job index {entry} is outside 0..{len(self.jobs) - 1}"
                )
            indices.append(entry)
        if len(set(indices)) != len(indices):
            raise CandidateDataError("'selected' contains duplicate job indices")

        # Recompute independently: this is the authoritative objective.
        ordered = sorted((self.jobs[i] for i in indices), key=lambda job: (job[0], job[1]))
        violations = []
        for previous, current in zip(ordered, ordered[1:]):
            if previous[1] > current[0]:  # half-open: end == start is compatible
                violations.append(
                    f"intervals [{previous[0]},{previous[1]}) and "
                    f"[{current[0]},{current[1]}) overlap"
                )

        reward = float(sum(job[2] for job in ordered))
        optimum = optimal_value(self.jobs)
        # The metric matches the in-container definition: reward / optimum, capped.
        ratio = min(1.0, max(0.0, reward / optimum)) if optimum else 1.0
        metrics = {
            self.primary_metric: ratio,
            "reward": reward,
            "exact_reference_reward": optimum,
            "job_count": float(len(indices)),
            "validity": 0.0 if violations else 1.0,
        }
        return metrics, tuple(violations)


#: Module-level scorer so ``studio_trusted.runner_bridge`` can find it.
SCORER = IntervalSchedulingTaskScorer()


def build_scorer() -> IntervalSchedulingTaskScorer:
    """Factory used by the runner bridge."""
    return IntervalSchedulingTaskScorer()


def scorer_source() -> str:
    """Source text for provenance hashing."""
    from pathlib import Path

    return Path(__file__).read_text(encoding="utf-8")
