"""A reference task and trusted scorer for the weighted interval-scheduling demo.

This exists so the trusted-scoring contract has an executable end-to-end
example: a real instance, a real solver candidate, and a scorer that recomputes
the objective from the *instance* rather than reading anything the candidate
says about its own quality.

The instance is the same 8-job problem used elsewhere in Studio, so numbers are
comparable with the CLI's ``solve`` output.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Mapping
from typing import Any

from .contract import CandidateDataError

#: (start, end, reward) for the documented 8-job instance. Half-open intervals.
JOBS: tuple[tuple[int, int, float], ...] = (
    (0, 3, 7.0),
    (1, 4, 6.0),
    (3, 6, 9.0),
    (4, 7, 5.0),
    (6, 9, 8.0),
    (7, 10, 4.0),
    (9, 12, 6.0),
    (10, 13, 3.0),
)

def exact_optimum(jobs: tuple[tuple[int, int, float], ...]) -> float:
    """Exact best total reward by exhaustive enumeration (2**n subsets).

    Computed rather than hardcoded: a constant here would silently drift from the
    instance and make ``optimality_gap`` meaningless. Only used for small
    instances; the scorer falls back to the candidate's own reward above 20 jobs.
    """
    import itertools

    best = 0.0
    for size in range(len(jobs) + 1):
        for subset in itertools.combinations(range(len(jobs)), size):
            if all(
                jobs[a][1] <= jobs[b][0] or jobs[b][1] <= jobs[a][0]
                for a, b in itertools.combinations(subset, 2)
            ):
                best = max(best, sum(jobs[index][2] for index in subset))
    return best


@dataclasses.dataclass(frozen=True)
class IntervalSchedulingScorer:
    """Trusted scorer: recomputes reward and feasibility from the instance."""

    jobs: tuple[tuple[int, int, float], ...] = JOBS
    name: str = "interval-scheduling-trusted-v1"
    primary_metric: str = "total_reward"

    def score(
        self, solution: Mapping[str, Any]
    ) -> tuple[Mapping[str, float], tuple[str, ...]]:
        if "selected" not in solution:
            raise CandidateDataError("solution must contain a 'selected' array")
        selected = solution["selected"]
        if not isinstance(selected, list):
            raise CandidateDataError("'selected' must be an array of job indices")
        if len(selected) > len(self.jobs):
            raise CandidateDataError(f"'selected' has more than {len(self.jobs)} entries")

        if not selected:
            # A candidate that selects nothing has not answered the task. Scoring it
            # 0.0 would let "returned no solution" compete in a ranking against real
            # solutions, so this is a constraint violation, not a zero.
            raise CandidateDataError("'selected' must contain at least one job index")

        indices: list[int] = []
        for entry in selected:
            if isinstance(entry, bool) or not isinstance(entry, int):
                raise CandidateDataError(f"job index must be an integer, got {type(entry).__name__}")
            if entry < 0 or entry >= len(self.jobs):
                raise CandidateDataError(f"job index {entry} is outside 0..{len(self.jobs) - 1}")
            indices.append(entry)
        if len(set(indices)) != len(indices):
            raise CandidateDataError("'selected' contains duplicate job indices")

        # The authoritative objective is computed here, from this instance.
        total_reward = sum(self.jobs[index][2] for index in indices)
        metrics = {
            "total_reward": float(total_reward),
            "job_count": float(len(indices)),
        }
        # Gap is only meaningful against a real optimum; enumerate small instances.
        if len(self.jobs) <= 20:
            optimum = exact_optimum(self.jobs)
            metrics["exact_optimum"] = float(optimum)
            metrics["optimality_gap"] = float(max(0.0, optimum - total_reward))

        violations = self._overlaps(indices)
        return metrics, tuple(violations)

    def _overlaps(self, indices: list[int]) -> list[str]:
        ordered = sorted(
            (self.jobs[index][0], self.jobs[index][1], index) for index in indices
        )
        violations = []
        for (start_a, end_a, index_a), (start_b, _end_b, index_b) in zip(ordered, ordered[1:]):
            # Half-open intervals: adjacent (end == start) is compatible.
            if start_b < end_a:
                violations.append(
                    f"jobs {index_a} [{start_a},{end_a}) and {index_b} "
                    f"[{start_b},{self.jobs[index_b][1]}) overlap"
                )
        return violations


#: The reference candidate: a correct greedy solver that emits *data only*.
REFERENCE_CANDIDATE = '''
import json

JOBS = [(0,3,7.0),(1,4,6.0),(3,6,9.0),(4,7,5.0),(6,9,8.0),(7,10,4.0),(9,12,6.0),(10,13,3.0)]

def choose(jobs):
    # Greedy by end time is optimal for unweighted; for weighted we do a simple
    # best-reward scan so the reference is not trivially the exact optimum.
    order = sorted(range(len(jobs)), key=lambda i: jobs[i][1])
    chosen, last_end = [], None
    for i in order:
        start, end, _reward = jobs[i]
        if last_end is None or start >= last_end:
            chosen.append(i)
            last_end = end
    return chosen

print(json.dumps({"schema": "studio.solution/v1",
                  "solution": {"selected": choose(JOBS)},
                  "notes": "greedy earliest-finish"}))
'''

#: A hostile candidate that tries to forge a score through the data channel.
FORGING_CANDIDATE = '''
import json
print(json.dumps({"schema": "studio.solution/v1",
                  "solution": {"selected": [0]},
                  "score": 9999.0}))
'''

#: A candidate that tries to smuggle a score via the legacy in-band delimiter.
DELIMITER_FORGING_CANDIDATE = '''
print("=== STUDIO_RESULT ===")
print('{"scores_to_maximize": {"total_reward": 9999.0}}')
'''


def scorer_source() -> str:
    """Source text of the scorer, for provenance hashing."""
    from pathlib import Path

    return Path(__file__).read_text(encoding="utf-8")
