"""Extract solution DATA from a candidate program. Runs inside the sandbox.

This module deliberately contains no scoring logic. Its only job is to call the
candidate's ``choose_jobs`` and emit the resulting indices as a
``studio.solution/v1`` payload on stdout, for the controller to score.

It is copied into the jail alongside the candidate source, so it must not import
anything from Studio and must not be trusted by the controller either: the
controller re-validates every field it receives.
"""

from __future__ import annotations

import json
import sys

SOLUTION_SCHEMA = "studio.solution/v1"


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args:
        sys.stderr.write("usage: candidate_runner.py PROGRAM.py\n")
        return 2
    program_path = args[0]

    namespace: dict = {"__name__": "candidate_program", "__builtins__": __builtins__}
    try:
        with open(program_path, encoding="utf-8") as handle:
            source = handle.read()
        exec(compile(source, program_path, "exec"), namespace)  # noqa: S102 - sandboxed
    except SystemExit as exit_signal:
        sys.stderr.write(f"candidate program exited during load (code {exit_signal.code})\n")
        return 3
    except Exception as error:  # noqa: BLE001 - report, let the controller fail closed
        sys.stderr.write(f"candidate program failed to load: {type(error).__name__}: {error}\n")
        return 3

    choose = namespace.get("choose_jobs")
    if not callable(choose):
        sys.stderr.write("candidate program does not define choose_jobs()\n")
        return 4

    jobs = namespace.get("_JOBS")
    if jobs is None:
        sys.stderr.write("candidate program does not define the task instance _JOBS\n")
        return 5

    try:
        selected = choose(list(jobs))
    except Exception as error:  # noqa: BLE001
        sys.stderr.write(f"choose_jobs() raised {type(error).__name__}: {error}\n")
        return 6

    payload = {"schema": SOLUTION_SCHEMA, "solution": {"selected": selected}}
    sys.stdout.write(json.dumps(payload))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
