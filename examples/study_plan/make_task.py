"""Write task.yaml: which courses to study in three days when time is short.

Every course is one yes/no variable: do you study it?

* a course you study is worth its VALUE;
* the hours of the courses you study, plus the hours you leave unused, must
  add up to the time you have. Every hour away from that total costs more than
  all the courses are worth together, so the best plan never breaks the limit.

The unused hours are five more yes/no variables (1, 2, 4, 8 and 16 hours), so
the solver can tell "unused" from "over the limit".

    python make_task.py        # rewrites task.yaml next to this file

Replace COURSES with your own list, run make_task.py, then run show_plan.py.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

DAYS = 3
HOURS_PER_DAY = 8
SEED = 0
MAX_VARIABLES = 20  # the solver's limit for this kind of problem

# (name, hours, value): how long the course takes, and how much it is worth to
# you. The value can be an exam weight, a number of credits, or a priority
# from 1 to 10. The courses below are example data; replace them.
COURSES: tuple[tuple[str, int, int], ...] = (
    ("Mathematics", 6, 10),
    ("Physics", 5, 8),
    ("Chemistry", 4, 6),
    ("Biology", 3, 5),
    ("History", 2, 3),
    ("Geography", 2, 2),
    ("Literature", 3, 4),
    ("Economics", 4, 7),
    ("Computer science", 5, 9),
    ("Statistics", 3, 6),
    ("Philosophy", 2, 2),
    ("Psychology", 3, 4),
    ("Foreign language", 4, 5),
    ("Music", 1, 1),
    ("Sports theory", 1, 2),
)


def capacity() -> int:
    """Hours available in total."""
    return DAYS * HOURS_PER_DAY


def slack_weights() -> tuple[int, ...]:
    """One weight per unused-hours variable: 1, 2, 4, 8 and 16 for 24 hours."""
    return tuple(1 << bit for bit in range(capacity().bit_length()))


def penalty() -> int:
    """Cost of one hour away from the time limit; more than everything is worth."""
    return sum(value for _name, _hours, value in COURSES) + 1


def check() -> None:
    """Refuse a list the solver cannot take, and say what to change."""
    for name, hours, value in COURSES:
        if isinstance(hours, bool) or not isinstance(hours, int) or hours < 1:
            raise SystemExit(f"{name}: hours must be a whole number of at least 1.")
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
            raise SystemExit(f"{name}: value must be a number of at least 0.")
    names = [name for name, _hours, _value in COURSES]
    if len(set(names)) != len(names):
        raise SystemExit("Two courses have the same name.")
    unused = len(slack_weights())
    count = len(COURSES) + unused
    if count > MAX_VARIABLES:
        raise SystemExit(
            f"{len(COURSES)} courses and {capacity()} hours need {count} yes/no variables "
            f"({len(COURSES)} courses plus {unused} for the unused hours), and the solver takes "
            f"{MAX_VARIABLES}. So at most {MAX_VARIABLES - unused} courses fit. Drop a course, or "
            "study fewer hours a day."
        )


def build_problem() -> dict[str, Any]:
    """The problem as Studio reads it: names, one weight per variable, pair weights.

    A plan scores the value of its courses, minus PENALTY for every hour by
    which (hours studied + hours unused) differs from the limit. Written out,
    that is one weight per variable and one weight per pair. The remaining
    constant, PENALTY * limit ** 2, is the same for every plan and is left out.
    """
    check()
    limit = capacity()
    cost = penalty()
    unused = slack_weights()
    names = [f"c{index:02d}" for index in range(1, len(COURSES) + 1)]
    names += [f"unused_{weight}" for weight in unused]
    weights = [hours for _name, hours, _value in COURSES] + list(unused)
    values = [value for _name, _hours, value in COURSES] + [0] * len(unused)
    linear = {
        name: value + cost * (2 * limit * weight - weight * weight)
        for name, weight, value in zip(names, weights, values)
    }
    pairs = list(zip(names, weights))
    quadratic = [
        [left, right, -2 * cost * left_weight * right_weight]
        for index, (left, left_weight) in enumerate(pairs)
        for right, right_weight in pairs[index + 1 :]
    ]
    return {
        "name": "study_plan",
        "variables": names,
        "linear": linear,
        "quadratic": quadratic,
    }


def best_value() -> float:
    """The highest total value that fits in the time limit, by dynamic programming."""
    best = [0] * (capacity() + 1)
    for _name, hours, value in COURSES:
        for used in range(capacity(), hours - 1, -1):
            best[used] = max(best[used], best[used - hours] + value)
    return best[capacity()]


def to_yaml(problem: dict[str, Any]) -> str:
    """The problem as the text of a task.yaml file."""
    lines = [
        '# Written by make_task.py. Edit that script, not this file.',
        'name: "study_plan"',
        "",
        "studio_search:",
        "  solver:",
        "    method: genetic",
        f"    seed: {SEED}",
        "    population_size: 96",
        "    generations: 160",
        "    problem:",
        f'      name: "{problem["name"]}"',
        "      variables: [" + ", ".join(problem["variables"]) + "]",
        "      linear:",
    ]
    lines += [f"        {name}: {weight}" for name, weight in problem["linear"].items()]
    lines.append("      quadratic:")
    lines += [f"        - [{left}, {right}, {weight}]" for left, right, weight in problem["quadratic"]]
    return "\n".join(lines) + "\n"


def main() -> None:
    target = Path(__file__).resolve().parent / "task.yaml"
    target.write_text(to_yaml(build_problem()), encoding="utf-8")
    print(f"wrote {target} ({len(COURSES)} courses, {capacity()} hours, best plan worth {best_value():g})")


if __name__ == "__main__":
    main()
