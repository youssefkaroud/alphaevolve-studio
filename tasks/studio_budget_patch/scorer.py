"""Controller-side trusted scorer for the budget-patch task.

Runs on the host in the Studio controller, never in the candidate's container.

The three protected helpers below (``_split_line_ending``, ``_reference_patch``,
``_make_case``) are copied **verbatim** from ``tasks/studio_budget_patch/program.py``
so the reference is byte-identical to the one the task declares, while living in
a file the candidate cannot import or monkeypatch. A parity test
(``tests/test_task_scorers.py``) asserts the copies still match the program, so
the two can never silently diverge.

The candidate supplies only what its function returned and whether it raised.
A score is computed here by regenerating every case and comparing against the
reference above, crediting a rejection only for a ``ValueError``, exactly as
``evaluate()`` does.
"""

from __future__ import annotations

import dataclasses
import random
import re
from collections.abc import Mapping
from typing import Any

from studio_trusted.contract import CandidateDataError

VALID_CASES = 64

INVALID_CASES: tuple[tuple[str, Any], ...] = (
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
)


def _split_line_ending(line: str) -> tuple[str, str]:
    if line.endswith("\r\n"):
        return line[:-2], "\r\n"
    if line.endswith("\n"):
        return line[:-1], "\n"
    return line, ""


def _reference_patch(text: str, budget: int) -> str:
    if isinstance(budget, bool) or not isinstance(budget, int) or not 1 <= budget <= 500:
        raise ValueError("invalid budget")

    lines = text.splitlines(keepends=True)
    in_budget = False
    base_indent = None
    target_indices = []
    for index, line in enumerate(lines):
        body, _ending = _split_line_ending(line)
        if not in_budget:
            if re.fullmatch(r"budget:[ \t]*(?:#.*)?", body):
                in_budget = True
            continue
        if not body.strip() or body.lstrip(" \t").startswith("#"):
            continue
        if not body[0].isspace():
            break
        key = re.match(r"^([ \t]+)[A-Za-z_][A-Za-z0-9_-]*[ \t]*:", body)
        if base_indent is None:
            if key is None:
                raise ValueError("malformed budget mapping")
            base_indent = key.group(1)
        if body.startswith(base_indent):
            child = body[len(base_indent):]
            if child.startswith((" ", "\t")):
                continue
            if re.match(r"^num_llm_calls[ \t]*:", child):
                target_indices.append(index)

    if base_indent is None or len(target_indices) != 1:
        raise ValueError("expected one direct budget.num_llm_calls field")

    target_index = target_indices[0]
    body, ending = _split_line_ending(lines[target_index])
    match = re.fullmatch(
        rf"({re.escape(base_indent)}num_llm_calls[ \t]*:[ \t]*)"
        r"\d+([ \t]*(?:#[^\r\n]*)?)",
        body,
    )
    if match is None:
        raise ValueError("malformed budget.num_llm_calls value")
    lines[target_index] = f"{match.group(1)}{budget}{match.group(2)}{ending}"
    return "".join(lines)


def _make_case(seed: int) -> tuple[str, int]:
    rng = random.Random(seed)
    newline = "\r\n" if seed % 3 == 0 else "\n"
    indent = " " * rng.choice((2, 3, 4, 6))
    old_budget = rng.randint(1, 500)
    new_budget = rng.randint(1, 500)
    header_comment = rng.choice(("", " # bounded run budget", " # keep this note"))
    value_comment = rng.choice(("", " # original cap", "  # do not discard"))
    coroutine_count = rng.randint(1, 4)
    target_line = f"{indent}num_llm_calls: {old_budget}{value_comment}"
    other_line = f"{indent}num_coroutines: {coroutine_count}"
    budget_fields = [target_line, other_line]
    if seed % 2:
        budget_fields.reverse()
    if seed % 7 == 0:
        budget_fields = [
            f"{indent}limits:",
            f"{indent}  num_llm_calls: 761",
            *budget_fields,
        ]
    if seed % 11 == 0:
        budget_fields = [
            f"{indent}note: |-",
            f"{indent}  num_llm_calls: 742",
            *budget_fields,
        ]
    if seed % 5 == 0:
        budget_fields.insert(0, f"{indent}# explanatory comment")
    metadata_lines = (
        ["metadata: {kind: example, num_llm_calls: 887}"]
        if seed % 4 == 0
        else ["metadata:", f"{indent}num_llm_calls: 887"]
    )
    lines = [
        f"name: task_{seed}",
        "problem_spec:",
        f'{indent}problem_description: "literal num_llm_calls: 913 is not a setting"',
        "",
        f"budget:{header_comment}",
        *budget_fields,
        "",
        "modules:",
        f"{indent}llm: GenAILLMClient",
        *metadata_lines,
    ]
    text = newline.join(lines)
    if seed % 4 != 0:
        text += newline
    return text, new_budget


@dataclasses.dataclass(frozen=True)
class BudgetPatchScorer:
    """Scores returned patch text against recomputed references."""

    name: str = "budget-patch-task-scorer-v1"
    primary_metric: str = "budget_patch_score"

    def score(
        self, solution: Mapping[str, Any]
    ) -> tuple[Mapping[str, float], tuple[str, ...]]:
        outputs = solution.get("outputs")
        if outputs is None:
            raise CandidateDataError("solution must contain an 'outputs' array")
        if not isinstance(outputs, list):
            raise CandidateDataError("'outputs' must be an array")
        expected_total = VALID_CASES + len(INVALID_CASES)
        if len(outputs) != expected_total:
            raise CandidateDataError(
                f"'outputs' must have exactly {expected_total} entries, got {len(outputs)}"
            )
        for position, entry in enumerate(outputs):
            if not isinstance(entry, str):
                raise CandidateDataError(
                    f"'outputs'[{position}] must be a string; got {type(entry).__name__}"
                )

        raised = solution.get("raised")
        if raised is None:
            raise CandidateDataError("solution must contain a 'raised' array")
        if not isinstance(raised, list):
            raise CandidateDataError("'raised' must be an array")
        if len(raised) != expected_total:
            raise CandidateDataError(
                f"'raised' must have exactly {expected_total} entries, got {len(raised)}"
            )
        for position, entry in enumerate(raised):
            if entry not in ("returned", "ValueError", "OtherError"):
                raise CandidateDataError(
                    f"'raised'[{position}] must be 'returned', 'ValueError' or 'OtherError'; "
                    f"got {entry!r}"
                )

        valid_passed = 0
        for seed in range(VALID_CASES):
            text, requested = _make_case(seed)
            try:
                expected = _reference_patch(text, requested)
            except ValueError:  # pragma: no cover - the generator produces valid cases
                continue
            if raised[seed] == "returned" and outputs[seed] == expected:
                valid_passed += 1

        invalid_rejected = sum(
            1
            for offset in range(len(INVALID_CASES))
            if raised[VALID_CASES + offset] == "ValueError"
        )

        total = VALID_CASES + len(INVALID_CASES)
        metrics = {
            self.primary_metric: (valid_passed + invalid_rejected) / total,
            "valid_case_accuracy": valid_passed / VALID_CASES,
            "invalid_rejection_rate": invalid_rejected / len(INVALID_CASES),
            "valid_passed": float(valid_passed),
            "invalid_rejected": float(invalid_rejected),
        }
        return metrics, ()


#: Singleton for the runner bridge.
SCORER = BudgetPatchScorer()


def build_scorer() -> BudgetPatchScorer:
    return BudgetPatchScorer()


def reference_patch(text: str, budget: int) -> str:
    return _reference_patch(text, budget)


def make_case(seed: int) -> tuple[str, int]:
    return _make_case(seed)
