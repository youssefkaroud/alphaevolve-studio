"""Extract decision DATA from a sonar-fusion candidate. Runs inside the sandbox.

The candidate exposes ``accept_sample(index, raw_cm) -> bool``. This runner
replays the task exactly as ``evaluate()`` does (per seed: the clean trace, the
noisy trace, then the outlier-replay window) and records the candidate's
decisions. It emits ``{"schema": ..., "solution": {"accepted": [...],
"cleanAccepted": [...]}}`` and never mentions a score. ``cleanAccepted`` holds
the decisions on the clean traces, which the controller needs because
``evaluate()`` compares each noisy estimate with the candidate's own clean
estimate and measures coverage on the clean trace.
"""

from __future__ import annotations

import json
import random
import sys

SOLUTION_SCHEMA = "studio.solution/v1"
TRUE_DISTANCE_CM = 137.0


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args:
        sys.stderr.write("usage: candidate_runner.py PROGRAM.py\n")
        return 2

    namespace: dict = {"__name__": "candidate_program", "__builtins__": __builtins__}
    try:
        with open(args[0], encoding="utf-8") as handle:
            source = handle.read()
        exec(compile(source, args[0], "exec"), namespace)  # noqa: S102 - sandboxed
    except SystemExit as exit_signal:
        sys.stderr.write(f"candidate program exited during load (code {exit_signal.code})\n")
        return 3
    except Exception as error:  # noqa: BLE001
        sys.stderr.write(f"candidate program failed to load: {type(error).__name__}: {error}\n")
        return 3

    accept = namespace.get("accept_sample")
    make_trace = namespace.get("_sensor_trace")
    if not callable(accept):
        sys.stderr.write("candidate program does not define accept_sample()\n")
        return 4
    if not callable(make_trace):
        sys.stderr.write("candidate program does not define the task's _sensor_trace()\n")
        return 5

    decisions: list[bool] = []
    clean_decisions: list[bool] = []
    try:
        for seed in range(12):
            for index, sample in make_trace(seed, noisy=False):
                clean_decisions.append(bool(accept(index, sample)))
            for index, sample in make_trace(seed, noisy=True):
                decisions.append(bool(accept(index, sample)))
            rng = random.Random(1000 + seed)
            for index in range(35):
                value = TRUE_DISTANCE_CM + rng.gauss(0, 4)
                if index in {3, 11, 24}:
                    value = rng.choice([4.0, 500.0])
                decisions.append(bool(accept(index % 7, value)))
    except Exception as error:  # noqa: BLE001
        sys.stderr.write(f"accept_sample() raised {type(error).__name__}: {error}\n")
        return 6

    sys.stdout.write(
        json.dumps(
            {
                "schema": SOLUTION_SCHEMA,
                "solution": {"accepted": decisions, "cleanAccepted": clean_decisions},
            }
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
