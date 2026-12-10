"""Measure one language model on the clarity benchmark.

The benchmark is :mod:`studio_models.clarity`. This script loads a causal
language model with ``transformers``, asks it to judge every item, and reports
how often it is right. It is the measurement a seat's accuracy claim comes
from, so the report keeps every answer, not only the totals.

It runs wherever the model can be loaded: a GitHub-hosted runner downloads the
model from the hub, a local checkout loads one from disk.

    python -m studio_models.evaluate_clarity --model Qwen/Qwen3-0.6B \\
        --out clarity.json --markdown clarity.md

Needs ``torch`` and ``transformers`` (``requirements-seats.txt``). The module
itself imports without them.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

from studio_models.clarity import LABEL_CLEAR, LABEL_UNCLEAR, SYSTEM_PROMPT, build_items, prompt_for

DEFAULT_ROOT = Path(__file__).resolve().parents[1]


def parse_answer(text: str) -> str:
    """Map a generated answer to ``clear``, ``unclear`` or ``other``.

    The first of the two words in the answer wins, so "UNCLEAR", "Unclear." and
    "It is unclear" all parse, and "clear, not unclear" stays clear.
    """
    lowered = text.lower()
    unclear = lowered.find(LABEL_UNCLEAR)
    clear = lowered.find(LABEL_CLEAR)
    if unclear >= 0 and (clear < 0 or unclear <= clear):
        return LABEL_UNCLEAR
    if clear >= 0:
        return LABEL_CLEAR
    return "other"


def load_model(model_id: str, dtype_name: str) -> tuple[Any, Any, Any, str]:
    """Return (tokenizer, model, torch, dtype label) for one model."""
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer

    dtype = {"float32": torch.float32, "bfloat16": torch.bfloat16}[dtype_name]
    tokenizer = AutoTokenizer.from_pretrained(model_id)
    if tokenizer.pad_token_id is None:
        tokenizer.pad_token_id = tokenizer.eos_token_id
    model = AutoModelForCausalLM.from_pretrained(model_id, dtype=dtype)
    model.eval()
    return tokenizer, model, torch, dtype_name


def build_prompt(tokenizer: Any, user_message: str) -> str:
    """Render one item as the model's own chat prompt."""
    messages = [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": user_message}]
    if getattr(tokenizer, "chat_template", None):
        # ``enable_thinking`` is read only by templates that have a thinking
        # mode; every other template ignores the variable.
        return tokenizer.apply_chat_template(
            messages, tokenize=False, add_generation_prompt=True, enable_thinking=False
        )
    return f"{SYSTEM_PROMPT}\n\n{user_message}\n\nAnswer:"


def answer_item(tokenizer: Any, model: Any, torch: Any, user_message: str, max_new_tokens: int) -> dict[str, Any]:
    """Ask the model to judge one item; return the answer and its first-token score."""
    prompt = build_prompt(tokenizer, user_message)
    inputs = tokenizer(prompt, return_tensors="pt")
    prompt_tokens = int(inputs["input_ids"].shape[1])
    with torch.no_grad():
        output = model.generate(
            **inputs,
            max_new_tokens=max_new_tokens,
            do_sample=False,
            pad_token_id=tokenizer.pad_token_id,
            output_scores=True,
            return_dict_in_generate=True,
        )
    generated = output.sequences[0][prompt_tokens:]
    answer = tokenizer.decode(generated, skip_special_tokens=True).strip()

    scored: str | None = None
    clear_id = tokenizer.encode("CLEAR", add_special_tokens=False)[0]
    unclear_id = tokenizer.encode("UNCLEAR", add_special_tokens=False)[0]
    if clear_id != unclear_id and output.scores:
        first = output.scores[0][0]
        scored = LABEL_UNCLEAR if float(first[unclear_id]) > float(first[clear_id]) else LABEL_CLEAR
    return {"answer": answer, "parsed": parse_answer(answer), "scored": scored, "promptTokens": prompt_tokens}


def evaluate(model_id: str, items: list[Any], *, dtype_name: str = "float32", max_new_tokens: int = 8) -> dict[str, Any]:
    """Run every item through one model and return the full report."""
    tokenizer, model, torch, dtype_label = load_model(model_id, dtype_name)
    torch.manual_seed(0)

    answers: list[dict[str, Any]] = []
    started = time.perf_counter()
    for index, item in enumerate(items, start=1):
        item_started = time.perf_counter()
        result = answer_item(tokenizer, model, torch, prompt_for(item), max_new_tokens)
        answers.append(
            {
                "itemId": item.item_id,
                "label": item.label,
                "defect": item.defect,
                "answer": result["answer"],
                "parsed": result["parsed"],
                "correct": result["parsed"] == item.label,
                "scored": result["scored"],
                "scoredCorrect": result["scored"] == item.label if result["scored"] else None,
                "promptTokens": result["promptTokens"],
                "seconds": round(time.perf_counter() - item_started, 3),
            }
        )
        if index % 10 == 0 or index == len(items):
            print(f"  {model_id}: {index}/{len(items)} items", file=sys.stderr, flush=True)
    elapsed = time.perf_counter() - started

    total = len(answers)
    clear = [row for row in answers if row["label"] == LABEL_CLEAR]
    unclear = [row for row in answers if row["label"] == LABEL_UNCLEAR]
    scored_rows = [row for row in answers if row["scoredCorrect"] is not None]
    by_defect: dict[str, dict[str, int]] = {}
    for row in unclear:
        bucket = by_defect.setdefault(str(row["defect"]), {"correct": 0, "total": 0})
        bucket["total"] += 1
        bucket["correct"] += int(row["correct"])

    def ratio(rows: list[dict[str, Any]], key: str = "correct") -> float:
        return round(sum(int(row[key]) for row in rows) / len(rows), 4) if rows else 0.0

    return {
        "model": model_id,
        "dtype": dtype_label,
        "items": total,
        "accuracy": ratio(answers),
        "scoredAccuracy": ratio(scored_rows, "scoredCorrect"),
        "clearAccuracy": ratio(clear),
        "unclearRecall": ratio(unclear),
        "alwaysUnclearBaseline": round(len(unclear) / total, 4) if total else 0.0,
        "unparsed": sum(1 for row in answers if row["parsed"] == "other"),
        "byDefect": dict(sorted(by_defect.items())),
        "seconds": round(elapsed, 1),
        "answers": answers,
    }


def render_markdown(report: dict[str, Any]) -> str:
    """Render one model's report as a Markdown section."""
    total = report["items"]
    correct = round(report["accuracy"] * total)
    clear_total = sum(1 for row in report["answers"] if row["label"] == LABEL_CLEAR)
    unclear_total = total - clear_total
    lines = [
        f"### {report['model']} ({report['dtype']})",
        "",
        "| measure | value |",
        "| :--- | ---: |",
        f"| accuracy, generated answer | {report['accuracy'] * 100:.1f}% ({correct}/{total}) |",
        f"| accuracy, first-token score | {report['scoredAccuracy'] * 100:.1f}% |",
        f"| clear passages judged clear | {report['clearAccuracy'] * 100:.1f}% ({round(report['clearAccuracy'] * clear_total)}/{clear_total}) |",
        f"| unclear passages caught | {report['unclearRecall'] * 100:.1f}% ({round(report['unclearRecall'] * unclear_total)}/{unclear_total}) |",
        f"| always-UNCLEAR baseline | {report['alwaysUnclearBaseline'] * 100:.1f}% |",
        f"| answers that did not parse | {report['unparsed']} |",
        f"| seconds per item | {report['seconds'] / total:.2f} |" if total else "| seconds per item | 0 |",
        "",
        "| defect | caught |",
        "| :--- | ---: |",
    ]
    for defect, bucket in report["byDefect"].items():
        lines.append(f"| {defect} | {bucket['correct']}/{bucket['total']} |")
    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--model", required=True, help="Hugging Face model id, or a local directory")
    parser.add_argument("--root", default=str(DEFAULT_ROOT), help="Repository root holding the benchmark documents")
    parser.add_argument("--dtype", choices=("float32", "bfloat16"), default="float32")
    parser.add_argument("--limit", type=int, default=0, help="Evaluate only the first N items (smoke runs)")
    parser.add_argument("--max-new-tokens", type=int, default=8)
    parser.add_argument("--out", help="Write the full report as JSON")
    parser.add_argument("--markdown", help="Write the Markdown section here")
    arguments = parser.parse_args(argv)

    items = build_items(arguments.root)
    if arguments.limit:
        items = items[: arguments.limit]
    report = evaluate(
        arguments.model, items, dtype_name=arguments.dtype, max_new_tokens=arguments.max_new_tokens
    )
    if arguments.out:
        Path(arguments.out).write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    section = render_markdown(report)
    if arguments.markdown:
        Path(arguments.markdown).write_text(section, encoding="utf-8")
    print(section)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
