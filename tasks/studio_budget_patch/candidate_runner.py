"""Extract patch OUTPUT DATA from a budget-patch candidate. Runs in the sandbox.

The candidate exposes ``update_budget_text(text, budget) -> str``. This runner
feeds it every case (valid first, then invalid) and emits, as data, the text it
returned and whether it raised. ``raised`` distinguishes the three outcomes
``evaluate()`` distinguishes: ``"returned"``, ``"ValueError"`` (the only
rejection the task credits), or ``"OtherError"``. It contains no reference
implementation and no scoring logic, so it cannot judge the candidate.
"""

from __future__ import annotations

import json
import sys

SOLUTION_SCHEMA = "studio.solution/v1"

#: Must match ``tasks/studio_budget_patch/scorer.py``.
VALID_CASES = 64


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

    update = namespace.get("update_budget_text")
    if not callable(update):
        sys.stderr.write("candidate program does not define update_budget_text()\n")
        return 4
    make_case = namespace.get("_make_case")
    if not callable(make_case):
        sys.stderr.write("candidate program does not define the task's _make_case()\n")
        return 5

    # The candidate's module carries the protected case generator for the 64
    # valid cases. The invalid cases are supplied literally so a candidate
    # cannot redefine which inputs count as invalid.
    invalid_cases = [
        ("name: missing_section\nmodules:\n  llm: GenAI\n", 5),
        ("name: missing_field\nbudget:\n  num_coroutines: 2\nmodules:\n  llm: GenAI\n", 5),
        ("name: elsewhere\nmetadata:\n  num_llm_calls: 40\n", 7),
        ("name: out_of_range\nbudget:\n  num_llm_calls: 40\n", 0),
        ("name: out_of_range\nbudget:\n  num_llm_calls: 40\n", 501),
        ("name: wrong_type\nbudget:\n  num_llm_calls: 40\n", 2.5),
        ("name: bool_type\nbudget:\n  num_llm_calls: 40\n", True),
        ("name: malformed_value\nbudget:\n  num_llm_calls: not-a-number\n", 5),
        ('name: quoted_value\nbudget:\n  num_llm_calls: "40"\n', 5),
        ("name: nested_only\nbudget:\n  limits:\n    num_llm_calls: 40\n", 5),
        ("name: duplicate_field\nbudget:\n  num_llm_calls: 40\n  num_llm_calls: 41\n", 5),
        ("name: outside_section\nbudget:\n  num_coroutines: 1\nmetadata: {}\n  num_llm_calls: 887\n", 5),
    ]

    cases = [make_case(seed) for seed in range(VALID_CASES)] + list(invalid_cases)
    outputs: list[str] = []
    raised: list[str] = []
    for text, requested in cases:
        try:
            outputs.append(str(update(text, requested)))
            raised.append("returned")
        except ValueError:
            outputs.append("")
            raised.append("ValueError")
        except Exception:  # noqa: BLE001 - reported as data, never judged here
            outputs.append("")
            raised.append("OtherError")

    sys.stdout.write(
        json.dumps(
            {"schema": SOLUTION_SCHEMA, "solution": {"outputs": outputs, "raised": raised}}
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
