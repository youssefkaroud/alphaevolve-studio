#!/usr/bin/env python3
"""Report what a GitHub-hosted runner can reach for the seat models.

The development sandbox reaches github.com and PyPI only. A runner has ordinary
outbound access, so this script measures which free text and model hosts answer
before a training job depends on them. It is read-only: it downloads small
probes, prints a report and writes nothing.

Usage: python .github/scripts/seat_data_probe.py [models.json]

``models.json`` is the response of the Hugging Face model search saved by the
workflow step that calls this script. Without it only the reachability probes
run.
"""

from __future__ import annotations

import json
import sys
import time
import urllib.error
import urllib.request
from typing import Any

USER_AGENT = "alphaevolve-studio-seat-probe/1.0"
TIMEOUT = 30

#: (label, URL, bytes to fetch; 0 means headers only).
PROBES = (
    ("gutenberg-home", "https://www.gutenberg.org/", 0),
    ("gutenberg-text", "https://www.gutenberg.org/cache/epub/1342/pg1342.txt", 4096),
    ("gutenberg-robots", "https://www.gutenberg.org/robots.txt", 0),
    ("huggingface-api", "https://huggingface.co/api/models?limit=1", 0),
    ("huggingface-file", "https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct/resolve/main/config.json", 0),
    ("huggingface-lfs", "https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct/resolve/main/model.safetensors", 1048576),
    ("pytorch-cpu-index", "https://download.pytorch.org/whl/cpu/torch/", 0),
    ("internet-archive", "https://archive.org/", 0),
    ("raw-github", "https://raw.githubusercontent.com/nltk/nltk_data/gh-pages/index.xml", 0),
    ("pypi", "https://pypi.org/simple/torch/", 0),
    ("npm", "https://registry.npmjs.org/js-tiktoken", 0),
)


def fetch(url: str, limit: int) -> tuple[int, int, float, str]:
    """Return (status, bytes read, seconds, detail) for one probe."""
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    if limit:
        request.add_header("Range", f"bytes=0-{limit - 1}")
    started = time.monotonic()
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            body = response.read(limit) if limit else b""
            return response.status, len(body), time.monotonic() - started, ""
    except urllib.error.HTTPError as error:
        return error.code, 0, time.monotonic() - started, f"HTTP {error.code}"
    except Exception as error:  # network failures of every kind are a result, not a crash
        return 0, 0, time.monotonic() - started, f"{type(error).__name__}: {error}"


def probe_hosts() -> None:
    print("## Host reachability from this runner\n")
    print("| probe | status | bytes | seconds | detail |")
    print("| :--- | ---: | ---: | ---: | :--- |")
    for label, url, limit in PROBES:
        status, size, seconds, detail = fetch(url, limit)
        print(f"| {label} | {status} | {size} | {seconds:.2f} | {detail} |")
    print()


def parameter_count(model: dict[str, Any]) -> int | None:
    safetensors = model.get("safetensors")
    if isinstance(safetensors, dict):
        total = safetensors.get("total")
        if isinstance(total, int):
            return total
    return None


def list_models(path: str, ceiling: int) -> None:
    print(f"## Apache-2.0 text-generation models up to {ceiling / 1e9:.1f}B parameters\n")
    try:
        with open(path, encoding="utf-8") as handle:
            models = json.load(handle)
    except (OSError, ValueError) as error:
        print(f"no model list: {error}\n")
        return
    if not isinstance(models, list):
        print("model list is not a JSON array\n")
        return
    rows = []
    for model in models:
        if not isinstance(model, dict):
            continue
        total = parameter_count(model)
        if total is None or total > ceiling:
            continue
        card = model.get("cardData") if isinstance(model.get("cardData"), dict) else {}
        rows.append(
            (
                int(model.get("downloads") or 0),
                str(model.get("id") or ""),
                total,
                str(card.get("license") or ""),
                str(model.get("lastModified") or "")[:10],
                "chat" if "conversational" in (model.get("tags") or []) else "",
            )
        )
    rows.sort(reverse=True)
    print(f"{len(rows)} of {len(models)} listed models are within the ceiling.\n")
    print("| model | parameters | downloads | license | modified | chat |")
    print("| :--- | ---: | ---: | :--- | :--- | :--- |")
    for downloads, name, total, license_name, modified, chat in rows[:60]:
        print(f"| {name} | {total / 1e9:.3f}B | {downloads} | {license_name} | {modified} | {chat} |")
    print()


def main(argv: list[str]) -> int:
    probe_hosts()
    if len(argv) > 1:
        list_models(argv[1], ceiling=1_000_000_000)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
