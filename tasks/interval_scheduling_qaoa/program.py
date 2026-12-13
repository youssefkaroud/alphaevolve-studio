"""Fixed-instance weighted interval scheduling task for local search integration.

The QUBO in task.yaml encodes the same eight jobs as this protected evaluator.
Candidate code is not executed by the Studio QUBO solver; normal AlphaEvolve
candidate execution remains subject to the readiness gate.
"""

import bisect
import math

_JOBS = (
    (0, 3, 5),
    (1, 4, 6),
    (3, 5, 4),
    (4, 7, 9),
    (5, 8, 7),
    (7, 9, 3),
    (8, 10, 4),
    (9, 11, 5),
)


# EVOLVE-BLOCK-START
def choose_jobs(jobs):
    """Return a valid high-value subset of half-open weighted intervals."""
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


def _optimal_value(jobs):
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
    if any(previous[1] > current[0] for previous, current in zip(ordered, ordered[1:])):
        return None
    value = sum(job[2] for job in ordered)
    if not math.isfinite(float(value)):
        return None
    return value


def evaluate():
    """Return validity and reward ratio against a protected exact reference."""
    optimum = _optimal_value(_JOBS)
    try:
        selected = choose_jobs(_JOBS)
        value = _schedule_value(_JOBS, selected)
    except Exception:  # noqa: BLE001 - malformed candidate output scores as invalid
        value = None
        selected = None
    valid = value is not None
    reward = value if valid else 0
    ratio = min(1.0, max(0.0, reward / optimum if optimum else 1.0))
    return {
        "scores_to_maximize": {
            "schedule_quality": ratio,
            "validity": 1.0 if valid else 0.0,
        },
        "output_artifacts": {
            "selected_indices": selected,
            "valid_schedule": valid,
            "reward": reward,
            "exact_reference_reward": optimum,
            "optimality_ratio": ratio,
        },
    }


if __name__ == "__main__":
    print(evaluate())
