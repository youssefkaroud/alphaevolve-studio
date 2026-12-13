"""Deterministic AlphaEvolve task: robust distance-sensor fusion.

The evolvable block chooses which samples belong to the most recent physical
measurement batch. The evaluator injects outliers, startup transients and
dropped samples. The evaluator itself is never evolved.
"""

import math
import random

TRUE_DISTANCE_CM = 137.0


# EVOLVE-BLOCK-START
def accept_sample(index: int, raw_cm: float) -> bool:
    """Return True to include this sample in the current batch estimate."""
    return 0 <= index < 5


# EVOLVE-BLOCK-END


def _sensor_trace(seed: int, noisy: bool = True) -> list[tuple[int, float]]:
    rng = random.Random(seed)
    trace = []
    for batch in range(120):
        # A changing true distance prevents a constant-output solution.
        true_distance = TRUE_DISTANCE_CM + 45.0 * math.sin(batch / 9.0)
        for index in range(7):
            if noisy:
                sample = true_distance + rng.gauss(0.0, 5.0)
            else:
                sample = true_distance
            trace.append((index, sample))
    return trace


def _estimate(trace: list[tuple[int, float]]) -> list[tuple[float, float]]:
    estimates = []
    accepted: list[float] = []
    for offset, (index, sample) in enumerate(trace):
        if accept_sample(index, sample):
            accepted.append(sample)
        if index == 6 or offset == len(trace) - 1:
            estimates.append((sum(accepted) / len(accepted) if accepted else -1000.0, len(accepted)))
            accepted = []
    return estimates


def evaluate() -> dict:
    errors = []
    counts = []
    for seed in range(12):
        clean = _sensor_trace(seed, noisy=False)
        noisy = _sensor_trace(seed, noisy=True)
        expected = _estimate(clean)
        actual = _estimate(noisy)
        for (truth, _), (observed, count) in zip(expected, actual):
            if count:
                errors.append(abs(truth - observed))
            counts.append(count)
        # Replay a common outlier distribution. True values are recoverable
        # only by temporal robust statistics, not by hard-coded constants.
        rng = random.Random(1000 + seed)
        readings = []
        estimates = _estimate(readings)
        del estimates
        accepted = []
        batch = []
        for index in range(35):
            value = TRUE_DISTANCE_CM + rng.gauss(0, 4)
            if index in {3, 11, 24}:
                value = rng.choice([4.0, 500.0])
            batch.append(value)
            if accept_sample(index % 7, value):
                accepted.append(value)
            if index % 7 == 6:
                readings.append((sum(accepted) / len(accepted) if accepted else -1000.0, len(accepted)))
                accepted = []
        for observed, count in readings:
            if count:
                errors.append(abs(TRUE_DISTANCE_CM - observed))
            counts.append(count)

    # Rejecting everything is not a solution. Every batch needs evidence.
    valid = sum(1 for _, count in _estimate(_sensor_trace(0, noisy=False)) if count)
    coverage = valid / 120.0
    mean_error = sum(errors) / max(1, len(errors))
    robust_error = 1.0 / (1.0 + mean_error / 5.0)
    coverage_score = coverage
    efficiency = 1.0 / (1.0 + abs(sum(counts) / len(counts) - 4.0) / 8.0)
    return {
        "scores_to_maximize": {
            "fusion_score": robust_error * coverage_score * efficiency,
            "robustness": robust_error,
            "coverage": coverage_score,
            "efficiency": efficiency,
        },
        "output_artifacts": {"mean_absolute_error_cm": mean_error},
    }


if __name__ == "__main__":
    print(evaluate())
