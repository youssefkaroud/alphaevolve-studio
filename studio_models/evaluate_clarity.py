"""Measure one language model on the clarity benchmark.

The benchmark is :mod:`studio_models.clarity`. This script loads a causal
language model with ``transformers``, asks it to judge every item, and reports
how often it is right. It is the measurement a seat's accuracy claim comes
from, so the report keeps every answer, not only the totals.

Asking a small instruction-tuned model "is this clear?" in one word is a weak
probe: the first measurement answered CLEAR to almost everything. The
protocols below are different ways of putting the same question, so that a
model's bias toward agreeing can be told apart from its inability to see a
defect.

``direct``
    The question, answered with one word.
``fewshot``
    The same question after six worked examples, three of each label.
``quote``
    Name the problem: copy the sentence that contains it, or write NONE.
``explain``
    Say what the problem is in one sentence, or write NONE. This is what a
    seat tells the person who has to judge its finding.
``think``
    The direct question with the model's own reasoning mode enabled, for
    models that have one. Slow on a CPU.

Two backends answer the same questions:

``transformers``
    The model is loaded with ``transformers`` and run in-process. Needs
    ``torch`` and ``transformers`` (``requirements-seats.txt``).
``llama``
    A llama.cpp server holds a quantized GGUF model and answers over its
    OpenAI-compatible chat endpoint (:mod:`studio_models.llama`). Needs no
    ``torch``; the model can be larger and its speed does not depend on the
    runner's CPU.

It runs wherever the model can be loaded: a GitHub-hosted runner downloads the
model from the hub, a local checkout loads one from disk.

    python -m studio_models.evaluate_clarity --model Qwen/Qwen3-0.6B \\
        --protocol fewshot --out clarity.json --markdown clarity.md
    python -m studio_models.evaluate_clarity --backend llama \\
        --model Qwen/Qwen3-8B-GGUF --protocol direct

The module itself imports without ``torch``.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path
from typing import Any

from studio_models.clarity import (
    LABEL_CLEAR,
    LABEL_UNCLEAR,
    ClarityItem,
    build_items,
    messages_for,
    normalise,
)
from studio_models.llama import DEFAULT_ENDPOINT, LlamaClient

DEFAULT_ROOT = Path(__file__).resolve().parents[1]

#: What holds the model and answers the questions.
BACKENDS = ("transformers", "llama")
#: The label of the quantization a GGUF model was loaded with, for the report.
DEFAULT_QUANT = "Q4_K_M"

#: How a model may be asked to judge an item.
PROTOCOLS = ("direct", "fewshot", "quote", "explain", "think")
#: The protocols whose answer is one word, so the verdict token can be scored.
VERDICT_PROTOCOLS = ("direct", "fewshot")
#: The protocols whose answer is a sentence, or NONE when there is no problem.
SENTENCE_PROTOCOLS = ("quote", "explain")
#: A content-free passage, used to measure the model's bias toward one verdict.
NULL_PASSAGE = "N/A"
#: A quoted sentence is longer than a verdict word.
QUOTE_TOKENS = 48
#: One sentence of explanation is longer than a quotation.
EXPLAIN_TOKENS = 64
#: The shares of clear passages a seat may flag by mistake at each operating point.
FALSE_ALARM_TARGETS = (0.0, 0.1, 0.2, 0.3)
#: Reasoning traces are long; a trace that does not finish is counted as such.
THINK_TOKENS = 256
_SPECIAL = re.compile(r"<\|[^|]*\|>")
_WORD = re.compile(r"[a-z0-9_.+-]+")


def parse_answer(text: str) -> str:
    """Map a one-word answer to ``clear``, ``unclear`` or ``other``.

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


def parse_quote(text: str) -> str:
    """Map a quote-protocol answer to ``clear``, ``unclear`` or ``other``."""
    stripped = text.strip().strip("`*_ \t\r\n").rstrip(".").upper()
    if not stripped:
        return "other"
    if stripped == "NONE" or stripped.startswith("NONE"):
        return LABEL_CLEAR
    return LABEL_UNCLEAR


def after_thinking(text: str) -> str:
    """Return the answer that follows a model's reasoning trace.

    A model with no reasoning mode answers directly, so its whole output is
    the answer. A trace that never closes has not produced an answer yet.
    """
    if "<think>" not in text:
        return _SPECIAL.sub("", text).strip()
    _, closed, answer = text.partition("</think>")
    return _SPECIAL.sub("", answer).strip() if closed else ""


def localized(answer: str, span: str | None) -> bool:
    """Whether an answer points at the text a mutation introduced."""
    if not span:
        return False
    haystack = normalise(answer).lower()
    needle = normalise(span).lower()
    if needle and needle in haystack:
        return True
    words = [word for word in _WORD.findall(needle) if len(word) >= 4]
    if not words:
        return False
    return sum(1 for word in words if word in haystack) / len(words) >= 0.6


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


def build_prompt(tokenizer: Any, messages: list[dict[str, str]], protocol: str) -> str:
    """Render a conversation as the model's own prompt."""
    if getattr(tokenizer, "chat_template", None):
        # ``enable_thinking`` is read only by templates that have a reasoning
        # mode; every other template ignores the variable.
        return tokenizer.apply_chat_template(
            messages,
            tokenize=False,
            add_generation_prompt=True,
            enable_thinking=protocol == "think",
        )
    turns = "\n\n".join(f"{message['role'].upper()}: {message['content']}" for message in messages)
    return f"{turns}\n\nASSISTANT:"


def token_budget(protocol: str, max_new_tokens: int) -> int:
    """How many tokens an answer may take: the caller's limit or the protocol's floor."""
    floor = {"quote": QUOTE_TOKENS, "explain": EXPLAIN_TOKENS, "think": THINK_TOKENS}.get(protocol, 0)
    return max(max_new_tokens, floor)


def answer_item(
    tokenizer: Any,
    model: Any,
    torch: Any,
    item: ClarityItem,
    protocol: str,
    max_new_tokens: int,
) -> dict[str, Any]:
    """Ask the model to judge one item under one protocol."""
    prompt = build_prompt(tokenizer, messages_for(item, protocol), protocol)
    inputs = tokenizer(prompt, return_tensors="pt")
    prompt_tokens = int(inputs["input_ids"].shape[1])
    budget = token_budget(protocol, max_new_tokens)
    with torch.no_grad():
        output = model.generate(
            **inputs,
            max_new_tokens=budget,
            do_sample=False,
            pad_token_id=tokenizer.pad_token_id,
            output_scores=True,
            return_dict_in_generate=True,
        )
    generated = output.sequences[0][prompt_tokens:]
    truncated = len(generated) >= budget and int(generated[-1]) != tokenizer.eos_token_id
    if protocol == "think":
        answer = after_thinking(tokenizer.decode(generated, skip_special_tokens=False))
    else:
        answer = tokenizer.decode(generated, skip_special_tokens=True).strip()

    logits: tuple[float, float] | None = None
    scored: str | None = None
    if protocol in VERDICT_PROTOCOLS and output.scores:
        clear_id = tokenizer.encode("CLEAR", add_special_tokens=False)[0]
        unclear_id = tokenizer.encode("UNCLEAR", add_special_tokens=False)[0]
        if clear_id != unclear_id:
            first = output.scores[0][0]
            logits = (float(first[clear_id]), float(first[unclear_id]))
            scored = LABEL_UNCLEAR if logits[1] > logits[0] else LABEL_CLEAR
    parsed = parse_quote(answer) if protocol in SENTENCE_PROTOCOLS else parse_answer(answer)
    return {
        "answer": answer,
        "parsed": parsed,
        "scored": scored,
        "logits": logits,
        "truncated": truncated,
        "promptTokens": prompt_tokens,
    }


def answer_with_llama(client: LlamaClient, item: ClarityItem, protocol: str, max_new_tokens: int) -> dict[str, Any]:
    """Ask a llama.cpp server to judge one item under one protocol."""
    result = client.answer(
        messages_for(item, protocol),
        max_tokens=token_budget(protocol, max_new_tokens),
        thinking=protocol == "think",
        logprobs=protocol in VERDICT_PROTOCOLS,
    )
    # The server separates a reasoning trace from the answer when it can; when
    # it cannot, the trace is still in the text and is stripped here.
    answer = after_thinking(result["answer"]) if protocol == "think" else result["answer"]
    logits = result["logits"]
    scored = None
    if logits is not None:
        scored = LABEL_UNCLEAR if logits[1] > logits[0] else LABEL_CLEAR
    parsed = parse_quote(answer) if protocol in SENTENCE_PROTOCOLS else parse_answer(answer)
    return {
        "answer": answer,
        "parsed": parsed,
        "scored": scored,
        "logits": logits,
        "truncated": result["truncated"],
        "promptTokens": result["promptTokens"],
    }


def _margins(answers: list[dict[str, Any]], label: str) -> list[float]:
    """How far the model prefers UNCLEAR over CLEAR on each item of one label."""
    return [row["logits"][1] - row["logits"][0] for row in answers if row["label"] == label and row.get("logits")]


def operating_points(answers: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """What a model catches when it is allowed to flag only so many clean passages.

    A model that answers UNCLEAR to everything catches every defect and is
    useless. The first-token scores give the margin by which it prefers
    UNCLEAR, and requiring a wider margin trades defects caught for fewer false
    alarms. Each point is the widest margin at which at most the allowed share
    of clear passages is flagged.

    An item the model gave no first-token score for is flagged at no margin and
    caught at no margin, so both shares are over every item of their label. The
    margins that set the points come from the scored items alone.
    """
    clear = sorted(_margins(answers, LABEL_CLEAR), reverse=True)
    unclear = _margins(answers, LABEL_UNCLEAR)
    if not clear or not unclear:
        return []
    clear_total = sum(1 for row in answers if row["label"] == LABEL_CLEAR)
    unclear_total = sum(1 for row in answers if row["label"] == LABEL_UNCLEAR)
    points: list[dict[str, Any]] = []
    for target in FALSE_ALARM_TARGETS:
        allowed = int(target * len(clear))
        margin = clear[allowed]
        points.append(
            {
                "allowedShare": target,
                "margin": round(margin, 4),
                "flaggedClear": sum(1 for value in clear if value > margin),
                "clearTotal": clear_total,
                "caughtUnclear": sum(1 for value in unclear if value > margin),
                "unclearTotal": unclear_total,
                "unscored": len(answers) - len(clear) - len(unclear),
            }
        )
    return points


def evaluate(
    model_id: str,
    items: list[ClarityItem],
    *,
    protocol: str = "direct",
    dtype_name: str = "float32",
    max_new_tokens: int = 8,
    backend: str = "transformers",
    endpoint: str = DEFAULT_ENDPOINT,
    quant: str = DEFAULT_QUANT,
    cache_prompt: bool = False,
) -> dict[str, Any]:
    """Run every item through one model under one protocol; return the report."""
    if protocol not in PROTOCOLS:
        raise ValueError(f"unknown protocol {protocol!r}; choose from {', '.join(PROTOCOLS)}")
    if backend not in BACKENDS:
        raise ValueError(f"unknown backend {backend!r}; choose from {', '.join(BACKENDS)}")
    if backend == "llama":
        client = LlamaClient(endpoint, model_id, cache_prompt=cache_prompt)
        dtype_label = quant

        def ask(item: ClarityItem, tokens: int) -> dict[str, Any]:
            return answer_with_llama(client, item, protocol, tokens)
    else:
        tokenizer, model, torch, dtype_label = load_model(model_id, dtype_name)
        torch.manual_seed(0)

        def ask(item: ClarityItem, tokens: int) -> dict[str, Any]:
            return answer_item(tokenizer, model, torch, item, protocol, tokens)

    # The verdict scores for a content-free passage: the model's standing bias.
    placeholder = ClarityItem("null", NULL_PASSAGE, LABEL_CLEAR, None, "null")
    bias = ask(placeholder, 1)["logits"] if protocol in VERDICT_PROTOCOLS else None

    answers: list[dict[str, Any]] = []
    started = time.perf_counter()
    for index, item in enumerate(items, start=1):
        item_started = time.perf_counter()
        result = ask(item, max_new_tokens)
        calibrated: str | None = None
        if bias is not None and result["logits"] is not None:
            clear, unclear = result["logits"]
            calibrated = LABEL_UNCLEAR if (unclear - bias[1]) > (clear - bias[0]) else LABEL_CLEAR
        answers.append(
            {
                "itemId": item.item_id,
                "label": item.label,
                "defect": item.defect,
                "answer": result["answer"],
                "parsed": result["parsed"],
                "correct": result["parsed"] == item.label,
                "scored": result["scored"],
                # Kept so the operating points, and any later threshold, can be
                # worked out from the report alone.
                "logits": result["logits"],
                "scoredCorrect": result["scored"] == item.label if result["scored"] else None,
                "calibrated": calibrated,
                "calibratedCorrect": calibrated == item.label if calibrated else None,
                "localized": localized(result["answer"], item.span) if protocol in SENTENCE_PROTOCOLS else None,
                "truncated": result["truncated"],
                "promptTokens": result["promptTokens"],
                "seconds": round(time.perf_counter() - item_started, 3),
            }
        )
        if index % 10 == 0 or index == len(items):
            print(f"  {model_id} [{protocol}]: {index}/{len(items)} items", file=sys.stderr, flush=True)
    elapsed = time.perf_counter() - started

    total = len(answers)
    clear = [row for row in answers if row["label"] == LABEL_CLEAR]
    unclear = [row for row in answers if row["label"] == LABEL_UNCLEAR]
    by_defect: dict[str, dict[str, int]] = {}
    for row in unclear:
        bucket = by_defect.setdefault(str(row["defect"]), {"correct": 0, "total": 0})
        bucket["total"] += 1
        bucket["correct"] += int(row["correct"])

    def ratio(rows: list[dict[str, Any]], key: str = "correct") -> float | None:
        present = [row for row in rows if row[key] is not None]
        return round(sum(int(row[key]) for row in present) / len(present), 4) if present else None

    return {
        "model": model_id,
        "backend": backend,
        "dtype": dtype_label,
        "protocol": protocol,
        "items": total,
        "accuracy": ratio(answers) or 0.0,
        "scoredAccuracy": ratio(answers, "scoredCorrect"),
        "calibratedAccuracy": ratio(answers, "calibratedCorrect"),
        "clearAccuracy": ratio(clear) or 0.0,
        "unclearRecall": ratio(unclear) or 0.0,
        "alwaysUnclearBaseline": round(len(unclear) / total, 4) if total else 0.0,
        "unparsed": sum(1 for row in answers if row["parsed"] == "other"),
        "truncated": sum(1 for row in answers if row["truncated"]),
        "localized": ratio(unclear, "localized") if protocol in SENTENCE_PROTOCOLS else None,
        "operatingPoints": operating_points(answers) if protocol in VERDICT_PROTOCOLS else [],
        "byDefect": dict(sorted(by_defect.items())),
        "seconds": round(elapsed, 1),
        "answers": answers,
    }


def _percent(value: float | None, count: int | None = None) -> str:
    if value is None:
        return "not applicable"
    text = f"{value * 100:.1f}%"
    return f"{text} ({round(value * count)}/{count})" if count else text


def render_markdown(report: dict[str, Any]) -> str:
    """Render one model's report as a Markdown section."""
    total = report["items"]
    clear_total = sum(1 for row in report["answers"] if row["label"] == LABEL_CLEAR)
    unclear_total = total - clear_total
    # The two scores exist only for the items the model gave a first-token
    # score for, so they carry their own count: a share of a part is not a
    # share of the whole.
    scored_total = sum(1 for row in report["answers"] if row.get("scoredCorrect") is not None)
    calibrated_total = sum(1 for row in report["answers"] if row.get("calibratedCorrect") is not None)
    lines = [
        f"### {report['model']} ({report['dtype']}, {report['protocol']} protocol)",
        "",
        "| measure | value |",
        "| :--- | ---: |",
        f"| accuracy, generated answer | {_percent(report['accuracy'], total)} |",
        f"| accuracy, first-token score | {_percent(report['scoredAccuracy'], scored_total)} |",
        f"| accuracy, bias-calibrated score | {_percent(report['calibratedAccuracy'], calibrated_total)} |",
        f"| clear passages judged clear | {_percent(report['clearAccuracy'], clear_total)} |",
        f"| unclear passages caught | {_percent(report['unclearRecall'], unclear_total)} |",
        f"| always-UNCLEAR baseline | {_percent(report['alwaysUnclearBaseline'])} |",
    ]
    if report["protocol"] == "quote":
        lines.append(f"| unclear passages whose sentence was quoted | {_percent(report['localized'], unclear_total)} |")
    if report["protocol"] == "explain":
        lines.append(
            f"| unclear passages whose explanation names the text | {_percent(report['localized'], unclear_total)} |"
        )
    if report["protocol"] in (*SENTENCE_PROTOCOLS, "think"):
        lines.append(f"| answers cut off at the token limit | {report['truncated']} |")
    lines += [
        f"| answers that did not parse | {report['unparsed']} |",
        f"| seconds per item | {report['seconds'] / total:.2f} |" if total else "| seconds per item | 0 |",
    ]
    # The operating points are a table of their own, and they come after the
    # measures table is complete: a blank line ends a table in Markdown, so
    # two rows placed after them would no longer belong to the table above.
    points = report.get("operatingPoints") or []
    if points:
        lines += [
            "",
            "When the model must prefer UNCLEAR by a wider margin, it flags fewer clear passages and catches fewer defects:",
            "",
            "| clear passages flagged | margin required | defects caught |",
            "| ---: | ---: | ---: |",
        ]
        for point in points:
            flagged = point["flaggedClear"] / point["clearTotal"]
            caught = point["caughtUnclear"] / point["unclearTotal"]
            lines.append(
                f"| {point['flaggedClear']}/{point['clearTotal']} ({flagged:.1%}) | {point['margin']:+.2f} "
                f"| {point['caughtUnclear']}/{point['unclearTotal']} ({caught:.1%}) |"
            )
        unscored = points[0].get("unscored", 0)
        if unscored:
            lines += [
                "",
                f"{unscored} of the {total} items had no first-token score for either word, "
                "and an item with no score is flagged at no margin and caught at no margin.",
            ]
    lines += [
        "",
        "| defect | caught |",
        "| :--- | ---: |",
    ]
    for defect, bucket in report["byDefect"].items():
        lines.append(f"| {defect} | {bucket['correct']}/{bucket['total']} |")
    lines += ["", _mistakes_table(report["answers"]), ""]
    return "\n".join(lines)


def _mistakes_table(answers: list[dict[str, Any]]) -> str:
    """The items the model judged wrongly, with what it said.

    A total says how often a model is wrong; this says where. It is also how
    a disagreement between a model and the benchmark's label is found: a
    passage the label calls clear and a careful reader would not.
    """
    wrong = [row for row in answers if row.get("correct") is False]
    if not wrong:
        return "Every item was judged as the benchmark labels it."
    lines = ["| item judged wrongly | benchmark label | the model's answer |", "| :--- | :--- | :--- |"]
    for row in wrong:
        answer = normalise(str(row.get("answer", ""))).replace("|", "\\|")
        if len(answer) > 200:
            answer = answer[:197] + "..."
        lines.append(f"| `{row['itemId']}` | {row['label']} | {answer or '(no answer)'} |")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--model", required=True, help="Hugging Face model id, or a local directory")
    parser.add_argument("--protocol", choices=PROTOCOLS, default="direct")
    parser.add_argument("--root", default=str(DEFAULT_ROOT), help="Repository root holding the benchmark documents")
    parser.add_argument("--backend", choices=BACKENDS, default="transformers")
    parser.add_argument("--dtype", choices=("float32", "bfloat16"), default="float32", help="transformers backend only")
    parser.add_argument("--endpoint", default=DEFAULT_ENDPOINT, help="llama backend: the server's chat endpoint")
    parser.add_argument("--quant", default=DEFAULT_QUANT, help="llama backend: the quantization, for the report")
    parser.add_argument(
        "--cache-prompt",
        action="store_true",
        help="llama backend: let the server re-use a shared prompt prefix (faster, not bit-identical)",
    )
    parser.add_argument("--limit", type=int, default=0, help="Evaluate only the first N items (smoke runs)")
    parser.add_argument("--max-new-tokens", type=int, default=8)
    parser.add_argument("--out", help="Write the full report as JSON")
    parser.add_argument("--markdown", help="Write the Markdown section here")
    arguments = parser.parse_args(argv)

    items = build_items(arguments.root)
    if arguments.limit:
        items = items[: arguments.limit]
    report = evaluate(
        arguments.model,
        items,
        protocol=arguments.protocol,
        dtype_name=arguments.dtype,
        max_new_tokens=arguments.max_new_tokens,
        backend=arguments.backend,
        endpoint=arguments.endpoint,
        quant=arguments.quant,
        cache_prompt=arguments.cache_prompt,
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
