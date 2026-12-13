"""Generic AlphaEvolve task template.

Replace the example objective with a deterministic, bounded evaluation for your
own project. Keep expensive or unsafe work inside evaluate() and return a
scores_to_maximize mapping.
"""

# EVOLVE-BLOCK-START
import math


def construct_candidate():
    """Evolve these values or replace this constructor."""
    return {
        "x": 0.25,
        "y": 0.75,
        "scale": 1.0,
    }


# EVOLVE-BLOCK-END


def evaluate():
    try:
        candidate = construct_candidate()
        x = float(candidate["x"])
        y = float(candidate["y"])
        scale = float(candidate["scale"])
    except Exception:  # noqa: BLE001 - reject malformed evolved candidates
        return {"scores_to_maximize": {"objective": -1.0e9}}

    if not all(math.isfinite(v) for v in (x, y, scale)):
        return {"scores_to_maximize": {"objective": -1.0e9}}
    if not (0.0 <= x <= 1.0 and 0.0 <= y <= 1.0 and 0.05 <= scale <= 10.0):
        return {"scores_to_maximize": {"objective": -1.0e9}}

    target_x, target_y = 0.73, 0.41
    error = math.hypot(x - target_x, y - target_y)
    objective = -error - 0.001 * abs(scale - 1.0)
    return {
        "scores_to_maximize": {"objective": objective},
        "output_artifacts": candidate,
    }
