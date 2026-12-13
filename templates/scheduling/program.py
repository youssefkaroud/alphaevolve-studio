"""Deterministic weighted-interval-scheduling optimization template.

The candidate returns indices of non-overlapping jobs. The protected evaluator
checks schedule validity and compares reward with an exact dynamic-programming
reference across reproducible scenarios. This is a local software benchmark,
not a security boundary for adversarial candidate code.
"""

import bisect
import math
import random


# EVOLVE-BLOCK-START
def choose_jobs(jobs):
    """Return indices of a high-value, non-overlapping job schedule.

    Each job is (start, end, value), and intervals are half-open: a job ending
    at time t can be followed by one starting at t. This baseline ranks jobs by
    value per unit duration and accepts each compatible job.
    """
    order = sorted(
        range(len(jobs)),
        key=lambda index: (
            -(jobs[index][2] / (jobs[index][1] - jobs[index][0])),
            jobs[index][1],
            index,
        ),
    )
    selected = []
    for index in order:
        start, end, _value = jobs[index]
        if all(end <= jobs[other][0] or start >= jobs[other][1] for other in selected):
            selected.append(index)
    return selected


# EVOLVE-BLOCK-END


def _make_case(seed: int, job_count: int = 72):
    rng = random.Random(seed)
    jobs = []
    for _ in range(job_count):
        start = rng.randrange(0, 180)
        end = start + rng.randrange(1, 31)
        value = rng.randrange(1, 81)
        jobs.append((start, end, value))
    return tuple(jobs)


def _optimal_value(jobs) -> int:
    ordered = sorted(jobs, key=lambda job: (job[1], job[0], job[2]))
    end_times = [job[1] for job in ordered]
    best = [0] * (len(ordered) + 1)
    for index, (start, _end, value) in enumerate(ordered):
        compatible_count = bisect.bisect_right(end_times, start, 0, index)
        best[index + 1] = max(best[index], value + best[compatible_count])
    return best[-1]


def _schedule_value(jobs, selected):
    if not isinstance(selected, (list, tuple)):
        return None
    if any(isinstance(index, bool) or not isinstance(index, int) for index in selected):
        return None
    if len(set(selected)) != len(selected):
        return None
    if any(index < 0 or index >= len(jobs) for index in selected):
        return None
    ordered = sorted((jobs[index] for index in selected), key=lambda job: (job[0], job[1]))
    for previous, current in zip(ordered, ordered[1:]):
        if previous[1] > current[0]:
            return None
    total = sum(job[2] for job in ordered)
    if not math.isfinite(float(total)):
        return None
    return total


def evaluate():
    """Score schedule quality over fixed, reproducible cases."""
    ratios = []
    invalid_cases = 0
    case_count = 16
    for seed in range(case_count):
        jobs = _make_case(seed)
        optimum = _optimal_value(jobs)
        try:
            selected = choose_jobs(jobs)
            value = _schedule_value(jobs, selected)
        except Exception:  # noqa: BLE001 - malformed evolved candidates fail closed
            value = None
        if value is None:
            invalid_cases += 1
            ratios.append(0.0)
        else:
            ratios.append(min(1.0, max(0.0, value / optimum if optimum else 1.0)))

    mean_ratio = sum(ratios) / len(ratios)
    return {
        "scores_to_maximize": {
            "schedule_quality": mean_ratio,
            "validity": (case_count - invalid_cases) / case_count,
        },
        "output_artifacts": {
            "cases_evaluated": case_count,
            "valid_cases": case_count - invalid_cases,
            "invalid_cases": invalid_cases,
            "mean_optimality_ratio": mean_ratio,
            "minimum_optimality_ratio": min(ratios),
        },
    }


if __name__ == "__main__":
    print(evaluate())
