"""Bounded self-improvement task for the Studio's YAML budget helper.

Only update_budget_text() is evolvable. The deterministic evaluator below it
checks that precisely one top-level budget.num_llm_calls value is changed.
"""

import random
import re


# EVOLVE-BLOCK-START
def update_budget_text(text: str, budget: int) -> str:
    """Override the direct task LLM-call budget without changing other text."""
    if isinstance(budget, bool) or not isinstance(budget, int) or not 1 <= budget <= 500:
        raise ValueError("budget must be an integer between 1 and 500")

    header = re.search(r"(?m)^budget:[ \t]*(?:#.*)?\r?$", text)
    if header is None:
        raise ValueError("missing top-level budget section")

    remainder = text[header.end():]
    next_section = re.search(r"(?m)^[A-Za-z_][A-Za-z0-9_-]*:", remainder)
    block_end = header.end() + next_section.start() if next_section else len(text)
    block = text[header.end():block_end]
    lines = block.splitlines(keepends=True)

    parsed_lines = []
    for line in lines:
        if line.endswith("\r\n"):
            parsed_lines.append((line[:-2], "\r\n"))
        elif line.endswith(("\r", "\n")):
            parsed_lines.append((line[:-1], line[-1:]))
        else:
            parsed_lines.append((line, ""))

    base_indent = None
    for body, _ending in parsed_lines:
        if not body.strip() or body.lstrip(" \t").startswith("#"):
            continue
        first_key = re.match(r"^([ \t]+)[A-Za-z_][A-Za-z0-9_-]*[ \t]*:", body)
        if first_key is None:
            raise ValueError("malformed top-level budget mapping")
        base_indent = first_key.group(1)
        break
    if base_indent is None:
        raise ValueError("missing top-level budget fields")

    target_key = re.compile(rf"^{re.escape(base_indent)}num_llm_calls[ \t]*:")
    target_indices = [
        index
        for index, (body, _ending) in enumerate(parsed_lines)
        if target_key.match(body)
    ]
    if len(target_indices) != 1:
        raise ValueError("expected exactly one direct budget.num_llm_calls field")

    target_index = target_indices[0]
    body, ending = parsed_lines[target_index]
    value = re.fullmatch(
        rf"({re.escape(base_indent)}num_llm_calls[ \t]*:[ \t]*)"
        r"(\d+)([ \t]*(?:#[^\r\n]*)?)",
        body,
    )
    if value is None:
        raise ValueError("malformed budget.num_llm_calls value")
    parsed_lines[target_index] = (f"{value.group(1)}{budget}{value.group(3)}", ending)
    updated = "".join(updated_body + updated_ending for updated_body, updated_ending in parsed_lines)
    return text[:header.end()] + updated + text[block_end:]
# EVOLVE-BLOCK-END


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


def evaluate() -> dict:
    valid_cases = [_make_case(seed) for seed in range(64)]
    valid_passed = 0
    for text, requested in valid_cases:
        try:
            actual = update_budget_text(text, requested)
            expected = _reference_patch(text, requested)
            valid_passed += actual == expected
        except Exception:
            pass

    invalid_cases = [
        ("name: missing_section\nmodules:\n  llm: GenAI\n", 5),
        ("name: missing_field\nbudget:\n  num_coroutines: 2\nmodules:\n  llm: GenAI\n", 5),
        ("name: elsewhere\nmetadata:\n  num_llm_calls: 40\n", 7),
        ("name: out_of_range\nbudget:\n  num_llm_calls: 40\n", 0),
        ("name: out_of_range\nbudget:\n  num_llm_calls: 40\n", 501),
        ("name: wrong_type\nbudget:\n  num_llm_calls: 40\n", 2.5),
        ("name: bool_type\nbudget:\n  num_llm_calls: 40\n", True),
        ("name: malformed_value\nbudget:\n  num_llm_calls: not-a-number\n", 5),
        ("name: quoted_value\nbudget:\n  num_llm_calls: \\\"40\\\"\n", 5),
        ("name: nested_only\nbudget:\n  limits:\n    num_llm_calls: 40\n", 5),
        ("name: duplicate_field\nbudget:\n  num_llm_calls: 40\n  num_llm_calls: 41\n", 5),
        ("name: outside_section\nbudget:\n  num_coroutines: 1\nmetadata: {}\n  num_llm_calls: 887\n", 5),
    ]
    invalid_rejected = 0
    for text, requested in invalid_cases:
        try:
            update_budget_text(text, requested)
        except ValueError:
            invalid_rejected += 1
        except Exception:
            pass

    total = len(valid_cases) + len(invalid_cases)
    score = (valid_passed + invalid_rejected) / total
    return {
        "scores_to_maximize": {
            "budget_patch_score": score,
            "valid_case_accuracy": valid_passed / len(valid_cases),
            "invalid_case_rejection": invalid_rejected / len(invalid_cases),
        },
        "output_artifacts": {
            "valid_cases_passed": valid_passed,
            "valid_cases_total": len(valid_cases),
            "invalid_cases_rejected": invalid_rejected,
            "invalid_cases_total": len(invalid_cases),
        },
    }
