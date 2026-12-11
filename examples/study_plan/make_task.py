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

import math
from pathlib import Path
from typing import Any

DAYS = 3
HOURS_PER_DAY = 8
SEED = 0
POPULATION = 96
GENERATIONS = 160
MAX_VARIABLES = 5000  # the most yes/no variables the search takes
MAX_STEPS = 500_000_000  # the most steps one search may take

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


def variable_count() -> int:
    """Yes/no variables for this list: one per course, plus the unused hours."""
    return len(COURSES) + len(slack_weights())


def pair_count() -> int:
    """Pair weights: the time limit needs one for every two variables."""
    return variable_count() * (variable_count() - 1) // 2


def steps() -> int:
    """What one search over this list costs: candidates times (variables + pair weights)."""
    return POPULATION * GENERATIONS * (variable_count() + pair_count())


def most_courses() -> int:
    """The longest list the default search can take within MAX_STEPS."""
    spare = MAX_STEPS // (POPULATION * GENERATIONS)
    return (math.isqrt(8 * spare + 1) - 1) // 2 - len(slack_weights())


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
    if variable_count() > MAX_VARIABLES:
        raise SystemExit(
            f"{len(COURSES)} courses and {capacity()} hours need {variable_count()} yes/no variables, "
            f"and the search takes {MAX_VARIABLES}."
        )
    if steps() > MAX_STEPS:
        raise SystemExit(
            f"{len(COURSES)} courses need {pair_count():,} pair weights, so the default search would take "
            f"{steps():,} steps and a search may take {MAX_STEPS:,}. At {HOURS_PER_DAY} hours a day the "
            f"longest list the default search can take is {most_courses()} courses. Use fewer courses, or "
            "lower POPULATION and GENERATIONS here."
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
        f"    population_size: {POPULATION}",
        f"    generations: {GENERATIONS}",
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
    if len(COURSES) > 15:
        print("note: with more than 15 courses the search does not always find the best plan;")
        print("      show_plan.py says when it falls short.")


if __name__ == "__main__":
    main()
