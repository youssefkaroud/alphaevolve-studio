"""Solve the study-plan task with Studio's local solver and print the plan.

    python show_plan.py

It runs the command you would type yourself,

    python studio.py solve examples/study_plan --json

and lists the courses to study, one line per day. Nothing leaves the machine:
the solver is a small classical search that lives in this repository.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from make_task import COURSES, DAYS, HOURS_PER_DAY, best_value, capacity

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


def spread(chosen: list[tuple[str, int, int]]) -> list[list[tuple[str, int]]]:
    """One way to share the hours out: fill each day in turn, in list order.

    A course that does not fit in what is left of a day continues the next day,
    so no day runs over as long as the total fits.
    """
    waiting = [[name, hours] for name, hours, _value in chosen]
    days: list[list[tuple[str, int]]] = []
    for _day in range(DAYS):
        left = HOURS_PER_DAY
        today: list[tuple[str, int]] = []
        while waiting and left:
            name, hours = waiting[0]
            share = min(left, hours)
            today.append((name, share))
            left -= share
            if share == hours:
                waiting.pop(0)
            else:
                waiting[0][1] = hours - share
        days.append(today)
    return days


def main() -> int:
    print("$ python studio.py solve examples/study_plan --json")
    completed = subprocess.run(
        [sys.executable, str(ROOT / "studio.py"), "solve", str(HERE), "--json"],
        capture_output=True,
        text=True,
        cwd=ROOT,
        check=False,
    )
    if completed.returncode != 0:
        sys.stderr.write(completed.stdout + completed.stderr)
        return completed.returncode

    bits = json.loads(completed.stdout)["solution"]["bitstring"]
    chosen = [course for bit, course in zip(bits, COURSES) if bit == "1"]
    hours = sum(hours for _name, hours, _value in chosen)
    value = sum(value for _name, _hours, value in chosen)
    print()
    if hours > capacity():
        print(f"The solver's plan needs {hours} hours, more than the {capacity()} available.")
        print("Try another seed in make_task.py.")
        return 1
    for day, items in enumerate(spread(chosen), start=1):
        used = sum(share for _name, share in items)
        courses = ", ".join(f"{name} {share} h" for name, share in items) or "free"
        print(f"Day {day} ({used} h): {courses}")
    print()
    print(
        f"{len(chosen)} courses, {hours} of {capacity()} hours, total value {value:g}; "
        f"the best possible value is {best_value():g}."
    )
    if value != best_value():
        print("The solver stopped short of the best plan. Try another seed in make_task.py.")
        return 1
    print("The solver found the best plan.")
    return 0


if __name__ == "__main__":
    main()
