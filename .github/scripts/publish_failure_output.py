#!/usr/bin/env python3
"""Copy a failed CI step's output into channels that survive a blocked log host.

GitHub serves raw job logs from Azure Blob Storage. Networks that allow
``api.github.com`` but not ``*.blob.core.windows.net`` (locked-down sandboxes,
some corporate proxies) cannot download them -- the API redirects and the
transfer dies with a TLS or DNS failure, so ``gh run view --log`` returns
nothing at all.

Annotations, the step summary, and the job's HTML page all come from
``api.github.com`` / ``github.com``, which such networks usually do allow. This
helper takes whatever a failing step managed to write and replays it there:

* a ``::error::`` annotation carrying the punchline (annotations have a ~64KB
  total budget per step, so this stays short),
* a collapsed, escaped copy in the step summary for the full context,
* a truncated copy in an env var the next step prints.

Usage from a step that is expected to fail::

    set +e
    pytest tests -q 2>&1 | tee "$LOGFILE"
    rc=${PIPESTATUS[0]}
    python .github/scripts/publish_failure_output.py "$LOGFILE" "$rc" --label "pytest"
    exit "$rc"

The script never raises and never changes the exit code -- a failure to publish
must not mask the original failure.

Expressions inside double colons MUST be escaped: GitHub strips ``::error::``
sequences and stops the annotation at the first newline, so raw log text would
either vanish or forge a second annotation.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

# GitHub stops reading an annotation after this and truncates long messages.
ANNOTATION_LIMIT = 4000
# Annotations share a per-step budget; keep well inside it.
SUMMARY_LIMIT = 60_000
COMMENT_LIMIT = 60_000
ENV_LIMIT = 60_000


def escape_data(text: str) -> str:
    """Escape a string for the message body of a workflow command."""
    return text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def escape_property(text: str) -> str:
    """Escape a string used as a ``key=value`` property value."""
    return escape_data(text).replace(":", "%3A").replace(",", "%2C")


def read_log(path: Path, limit: int) -> str:
    try:
        raw = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:  # pragma: no cover - defensive
        return f"(could not read {path}: {exc})"
    if len(raw) <= limit:
        return raw
    head = limit * 2 // 3
    tail = limit - head
    omitted = len(raw) - head - tail
    return (
        raw[:head]
        + f"\n\n... [{omitted:,} characters omitted] ...\n\n"
        + raw[-tail:]
    )


def neutralize_commands(text: str) -> str:
    """Defuse ``::command::`` lines so log text cannot forge workflow commands.

    The runner parses workflow commands by prefix. Log content is
    attacker-influenced (a test can print anything), so a line that would be
    read as a command gets its leading ``::`` rewritten to ``\\:\\:``.

    Indenting the line would read more cleanly, but it would make the defence
    depend on the runner not trimming whitespace. Rewriting the prefix does not
    depend on that: the line now starts with a backslash, which no parser
    treats as a command, and the original text stays legible.
    """
    def fix(line: str) -> str:
        stripped = line.lstrip()
        if not stripped.startswith("::"):
            return line
        indent = line[: len(line) - len(stripped)]
        return indent + "\\:\\:" + stripped[2:]

    return "\n".join(fix(line) for line in text.split("\n"))


_PUNCHLINE_MARKERS = (
    ("AssertionFailedError", 100),
    ("AssertionError", 100),
    ("FAILED ", 100),
    ("Failure:", 90),
    ("failures=", 80),
    ("errors=", 80),
    ("[ERROR]", 60),
    ("Error:", 40),
    ("Traceback", 30),
)


def pick_punchline(text: str) -> str:
    """Return the most useful one-liner we can find in the log.

    Scans from the end and keeps the highest-scoring match, so an
    ``AssertionError`` beats a ``short test summary`` banner that sits below it.
    """
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not lines:
        return "(no output captured)"
    best_line = ""
    best_score = -1
    for line in reversed(lines):
        score = max((weight for marker, weight in _PUNCHLINE_MARKERS if marker in line), default=0)
        if score > best_score:
            best_line, best_score = line, score
        if best_score >= 100:
            break
    return (best_line or lines[-1])[:500]


def write(path_var: str, text: str) -> None:
    path = os.environ.get(path_var)
    if not path:
        return
    try:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(text)
            if not text.endswith("\n"):
                handle.write("\n")
    except OSError:  # pragma: no cover - defensive
        pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("logfile", help="file holding the failing step's output")
    parser.add_argument("returncode", nargs="?", type=int, default=1)
    parser.add_argument("--label", default="step", help="short name for the failing step")
    args = parser.parse_args(argv)

    path = Path(args.logfile)
    text = read_log(path, SUMMARY_LIMIT)
    punchline = pick_punchline(text)

    # 1. Annotation: the punchline, escaped so it cannot forge commands.
    print(
        f"::error title={escape_property(args.label + ' failed')}::"
        f"{escape_data(punchline)}"
    )

    # 2. Step summary: full tail, collapsed and fenced.
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        detail = neutralize_commands(read_log(path, ANNOTATION_LIMIT))
        write(
            "GITHUB_STEP_SUMMARY",
            f"<details><summary><code>{args.label}</code> failed "
            f"(exit {args.returncode}) - output tail</summary>\n\n"
            f"```text\n{detail}\n```\n\n</details>",
        )

    # 3. Env var so a follow-up step can print it into the step's own log.
    #    Only useful for infrastructure that exposes it; harmless otherwise.
    if os.environ.get("GITHUB_ENV"):
        fresh = neutralize_commands(read_log(path, ENV_LIMIT))
        delimiter = "EOF_CI_OUTPUT_9f2c"
        while delimiter in fresh:
            delimiter += "_x"
        write(
            "GITHUB_ENV",
            f"CI_FAILURE_OUTPUT<<{delimiter}\n{fresh}\n{delimiter}",
        )

    # 4. Ordinary stdout, in case the runner surfaces it somewhere reachable.
    sys.stdout.write(
        f"\n----- {args.label} output tail (also in $CI_FAILURE_OUTPUT) -----\n"
        f"{neutralize_commands(punchline)}\n"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
