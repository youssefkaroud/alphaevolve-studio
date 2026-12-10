"""Controller-side trusted scorer for the sonar-fusion task.

Runs on the host in the Studio controller, never inside the candidate's
container. The candidate only supplies its *decision rule as data*: for each
chronological sample, did it accept the reading?

The point of the data contract here is that the candidate cannot express "and
the score is 1.0". It can only express policy. Every number — mean error,
coverage, efficiency, fusion score — is recomputed below by iterating exactly
the batches in ``program.py`` and calling the candidate's decisions as a lookup.

Two decision arrays are needed, because ``evaluate()`` uses the candidate's
policy twice: ``accepted`` holds the decisions on the noisy traces and the
outlier-replay windows, and ``cleanAccepted`` the decisions on the clean traces,
which are the candidate's own reference estimates and its coverage.

If the candidate emits decisions of the wrong length or type, that is a data
violation and the run fails closed.
"""

from __future__ import annotations

import dataclasses
import math
import random
from collections.abc import Mapping
from typing import Any

from studio_trusted.contract import CandidateDataError

#: Must match ``tasks/sonar_fusion/program.py``.
TRUE_DISTANCE_CM = 137.0
BATCHES = 120
SAMPLES_PER_BATCH = 7
TRACE_SEEDS = 12
TOTAL_SAMPLES = TRACE_SEEDS * (BATCHES * SAMPLES_PER_BATCH + 35)
CLEAN_SAMPLES = TRACE_SEEDS * BATCHES * SAMPLES_PER_BATCH
NOISE_SIGMA = 5.0


def _true_distance(batch: int) -> float:
    return TRUE_DISTANCE_CM + 45.0 * math.sin(batch / 9.0)


def _sensor_trace(seed: int, noisy: bool = True) -> list[tuple[int, float]]:
    """Verbatim from tasks/sonar_fusion/program.py (parity-tested)."""
    rng = random.Random(seed)
    trace = []
    for batch in range(BATCHES):
        true_distance = TRUE_DISTANCE_CM + 45.0 * math.sin(batch / 9.0)
        for index in range(SAMPLES_PER_BATCH):
            if noisy:
                sample = true_distance + rng.gauss(0.0, NOISE_SIGMA)
            else:
                sample = true_distance
            trace.append((index, sample))
    return trace


@dataclasses.dataclass(frozen=True)
class SonarFusionScorer:
    """Recomputes fusion_score from a candidate's accept/reject decisions."""

    name: str = "sonar-fusion-task-scorer-v1"
    primary_metric: str = "fusion_score"
    seed: int = 2026

    def score(
        self, solution: Mapping[str, Any]
    ) -> tuple[Mapping[str, float], tuple[str, ...]]:
        decisions = solution.get("accepted")
        if decisions is None:
            raise CandidateDataError("solution must contain an 'accepted' array")
        if not isinstance(decisions, list):
            raise CandidateDataError("'accepted' must be an array of booleans")
        if len(decisions) != TOTAL_SAMPLES:
            raise CandidateDataError(
                f"'accepted' must have exactly {TOTAL_SAMPLES} entries "
                f"(one per chronological sample), got {len(decisions)}"
            )
        for position, decision in enumerate(decisions):
            if not isinstance(decision, bool):
                raise CandidateDataError(
                    f"'accepted'[{position}] must be a boolean, "
                    f"got {type(decision).__name__}"
                )

        clean_decisions = solution.get("cleanAccepted")
        if clean_decisions is None:
            raise CandidateDataError("solution must contain a 'cleanAccepted' array")
        if not isinstance(clean_decisions, list):
            raise CandidateDataError("'cleanAccepted' must be an array of booleans")
        if len(clean_decisions) != CLEAN_SAMPLES:
            raise CandidateDataError(
                f"'cleanAccepted' must have exactly {CLEAN_SAMPLES} entries "
                f"(one per clean-trace sample), got {len(clean_decisions)}"
            )
        for position, decision in enumerate(clean_decisions):
            if not isinstance(decision, bool):
                raise CandidateDataError(
                    f"'cleanAccepted'[{position}] must be a boolean, "
                    f"got {type(decision).__name__}"
                )

        metrics = self._recompute(decisions, clean_decisions)
        violations: tuple[str, ...] = ()
        return metrics, violations

    def _recompute(self, decisions: list[bool], clean_decisions: list[bool]) -> dict[str, float]:
        """Reproduce ``evaluate()`` with the candidate's decisions applied.

        Ported faithfully from ``tasks/sonar_fusion/program.py``, including the
        second phase that replays a common outlier distribution over 35-sample
        windows. The candidate's decisions replace the live ``accept_sample()``
        call in both phases; every number is recomputed here. The reference
        estimate of each batch is the candidate's own estimate on the clean
        trace, exactly as ``evaluate()`` computes it.
        """
        errors: list[float] = []
        counts: list[int] = []
        cursor = 0
        clean_cursor = 0

        def estimates(trace, decisions_slice):
            out = []
            accepted: list[float] = []
            for offset, (index, sample) in enumerate(trace):
                if decisions_slice[offset]:
                    accepted.append(sample)
                if index == SAMPLES_PER_BATCH - 1 or offset == len(trace) - 1:
                    mean = sum(accepted) / len(accepted) if accepted else -1000.0
                    out.append((mean, len(accepted)))
                    accepted = []
            return out

        for seed in range(TRACE_SEEDS):
            clean = _sensor_trace(seed, noisy=False)
            noisy = _sensor_trace(seed, noisy=True)
            clean_span = len(clean)
            truth_pairs = estimates(clean, clean_decisions[clean_cursor : clean_cursor + clean_span])
            clean_cursor += clean_span
            span = len(noisy)
            observed_pairs = estimates(noisy, decisions[cursor : cursor + span])
            cursor += span
            for (truth, _), (observed, count) in zip(truth_pairs, observed_pairs):
                if count:
                    errors.append(abs(truth - observed))
                counts.append(count)

            # Outlier-replay phase: 35 readings per seed, batches reset every 7.
            rng = random.Random(1000 + seed)
            accepted: list[float] = []
            readings: list[tuple[float, int]] = []
            for index in range(35):
                value = TRUE_DISTANCE_CM + rng.gauss(0, 4)
                if index in {3, 11, 24}:
                    value = rng.choice([4.0, 500.0])
                take = decisions[cursor]
                cursor += 1
                if take:
                    accepted.append(value)
                if index % 7 == 6:
                    mean = sum(accepted) / len(accepted) if accepted else -1000.0
                    readings.append((mean, len(accepted)))
                    accepted = []
            for observed, count in readings:
                if count:
                    errors.append(abs(TRUE_DISTANCE_CM - observed))
                counts.append(count)

        if cursor != len(decisions):
            raise CandidateDataError(
                f"'accepted' length {len(decisions)} does not match the "
                f"{cursor} decisions the task consumes"
            )
        if clean_cursor != len(clean_decisions):
            raise CandidateDataError(
                f"'cleanAccepted' length {len(clean_decisions)} does not match the "
                f"{clean_cursor} decisions the task consumes"
            )

        # Coverage is the candidate's own evidence on the clean trace of seed 0,
        # exactly as the task measures it.
        clean_pairs = estimates(
            _sensor_trace(0, noisy=False), clean_decisions[: BATCHES * SAMPLES_PER_BATCH]
        )
        coverage = sum(1 for _mean, count in clean_pairs if count) / float(BATCHES)
        mean_error = sum(errors) / max(1, len(errors))
        robust_error = 1.0 / (1.0 + mean_error / 5.0)
        mean_count = sum(counts) / len(counts)
        efficiency = 1.0 / (1.0 + abs(mean_count - 4.0) / 8.0)
        return {
            self.primary_metric: robust_error * coverage * efficiency,
            "robustness": robust_error,
            "coverage": coverage,
            "efficiency": efficiency,
            "mean_absolute_error_cm": mean_error,
            "mean_samples_per_batch": mean_count,
        }


#: Singleton for the runner bridge.
SCORER = SonarFusionScorer()


def build_scorer() -> SonarFusionScorer:
    return SonarFusionScorer()


def expected_decisions() -> list[int]:
    """The positions the candidate must decide, for the runner to encode."""
    return list(range(TOTAL_SAMPLES))
