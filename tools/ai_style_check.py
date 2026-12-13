#!/usr/bin/env python3
"""Measure AI-writing signals in this repository's prose.

The signals below are drawn from documented editorial practice rather than
folklore: WikiProject AI Cleanup's "Signs of AI writing", the staccato/hedge
lists circulated after the 2024-2026 vocabulary studies, and the structural
observations (tricolon, negative parallelism, trailing participles) that
detection research keeps reproducing.

Two honest caveats, because a linter that oversells itself is itself a tell:

1. None of these markers prove authorship. Human writers use every one of them.
   A cluster is a reason to read a passage again, not a verdict.
2. Technical writing legitimately contains words like "robust" and "interface".
   This tool reports density so a human can judge, and only fails a build on
   settings the project has explicitly chosen.

Usage:
    python3 tools/ai_style_check.py                # report
    python3 tools/ai_style_check.py --json         # machine-readable
    python3 tools/ai_style_check.py --limit 0      # fail on any finding
"""

from __future__ import annotations

import argparse
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

#: Markdown that is prose. Per-task READMEs are included; vendored third-party
#: text is not, because the project does not author it.
SKIP_PARTS = {"THIRD_PARTY_NOTICES.md", "LICENSE", "NOTICE"}
SKIP_DIRS = {".git", ".venv", "build", "node_modules", "vendor", "target"}

# ---------------------------------------------------------------------------
# Marker tables
# ---------------------------------------------------------------------------

#: Inflated vocabulary that models over-predict. Weighted by how strong a tell
#: it is, per the sources: the faded GPT-4 words score lower than the current
#: stylistic ones, because the current ones are what reviewers notice.
LEXICAL = {
    r"\bdelve[sd]?\b": 3,
    r"\btapestry\b": 3,
    r"\bintricate\b": 2,
    r"\bunderscor(e|es|ed|ing)\b": 3,
    r"\bshowcas(e|es|ed|ing)\b": 3,
    r"\bpivotal\b": 3,
    r"\btestament\b": 2,
    r"\bmeticulous(ly)?\b": 2,
    r"\bbolster(s|ed|ing)?\b": 2,
    r"\bgarner(s|ed|ing)?\b": 2,
    r"\binterplay\b": 2,
    r"\bvibrant\b": 2,
    r"\bseamless(ly)?\b": 3,
    r"\bleverage(s|d|ing)?\b": 3,
    r"\bempower(s|ed|ing)?\b": 2,
    r"\bfoster(s|ed|ing)?\b": 2,
    r"\bcrucial(ly)?\b": 2,
    r"\brobust\b": 1,
    r"\bcomprehensive(ly)?\b": 2,
    r"\bcutting-edge\b": 3,
    r"\bworld-class\b": 3,
    r"\bbest-in-class\b": 3,
    r"\bgame-chang(er|ing)\b": 3,
    r"\bparadigm shift\b": 3,
}

#: Throat-clearing and hedges that delay the point.
HEDGES = {
    r"\bit is important to note\b": 3,
    r"\bit is worth noting\b": 3,
    r"\bit'?s worth noting\b": 3,
    r"\bplays? a (significant|key|crucial|pivotal) role\b": 3,
    r"\bin the realm of\b": 3,
    r"\bnavigat(e|ing) the (complex|complicated)\b": 3,
    r"\bwhen it comes to\b": 1,
    r"\bat the end of the day\b": 2,
}

#: Stock transitions, flagged only when they open a sentence.
TRANSITIONS = {
    r"^\s*(?:[-*]\s+)?Furthermore[,:]": 2,
    r"^\s*(?:[-*]\s+)?Moreover[,:]": 2,
    r"^\s*(?:[-*]\s+)?Additionally[,:]": 2,
    r"^\s*(?:[-*]\s+)?Notably[,:]": 2,
}

#: Vague attribution: implies evidence without naming it.
WEASEL = {
    r"\bsources suggest\b": 3,
    r"\bexperts (have )?(noted|said|agree)\b": 3,
    r"\bit (is|has been) (widely )?(believed|noted|observed)\b": 3,
    r"\bhas been associated with\b": 2,
    r"\bis (widely )?considered\b": 2,
    r"\bmany (believe|argue)\b": 2,
}

#: Generic openings.
OPENERS = {
    r"^In recent years\b": 3,
    r"^Throughout history\b": 3,
    r"^In today'?s\b": 3,
    r"^Since the (dawn|beginning) of\b": 3,
}

# ---------------------------------------------------------------------------
# Structural patterns
# ---------------------------------------------------------------------------

#: "It's not X, it's Y" / "not just X, but Y" / "less about X, more about Y".
NEGATIVE_PARALLELISM = [
    re.compile(r"\bnot (?:just|only) [^.!?]{2,80}? but\b", re.I),
    re.compile(r"\bit(?:'s| is) not [^.!?]{2,60}, it(?:'s| is)\b", re.I),
    # "X is not just A, it's B" -- the comma form, which the 'but' variant misses.
    re.compile(r"\bnot (?:just|only) [^.!?]{2,60}, (?:it|this|that)(?:'s| is)\b", re.I),
    re.compile(r"\bless (?:about|like) [^.!?]{2,60}, more (?:about|like)\b", re.I),
]

#: Trailing participle clauses that announce significance after the fact.
TRAILING_PARTICIPLE = re.compile(
    r",\s+(?:reflect|emphasiz|highlight|underscor|showcas|demonstrat|signal)"
    r"(?:ing|es)\s+(?:the|its|a)\b",
    re.I,
)

FENCE = re.compile(r"^```")
INLINE_CODE = re.compile(r"`[^`\n]+`")
MD_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
HEADING = re.compile(r"^(#{1,6})\s+(.*)$")
BULLET = re.compile(r"^\s*[-*+]\s+")
TABLE_ROW = re.compile(r"^\s*\|")

SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")

#: Product and protocol names that are always capitalised. A heading containing
#: one is not Title Case in the stylistic sense, so it is not a tell.
PROPER_NOUNS = frozenset(
    {
        "PostgreSQL",
        "Supabase",
        "SQLite",
        "Java",
        "Spring",
        "Maven",
        "Flyway",
        "Hibernate",
        "Swagger",
        "OpenAPI",
        "GitHub",
        "Docker",
        "Python",
        "Unix",
        "Linux",
        "H2",
        "OS",
        "API",
        "REST",
        "CLI",
        "JSON",
        "XML",
        "TOON",
        "AlphaEvolve",
        "Studio",
        "Gemini",
        "Google",
        "DeepMind",
        "Windows",
        "macOS",
    }
)


@dataclass
class Hit:
    path: str
    line: int
    kind: str
    text: str
    weight: int

    def as_dict(self) -> dict:
        return {
            "path": self.path,
            "line": self.line,
            "kind": self.kind,
            "text": self.text.strip()[:160],
            "weight": self.weight,
        }


@dataclass
class FileReport:
    path: str
    prose_lines: int = 0
    words: int = 0
    hits: list[Hit] = field(default_factory=list)
    sentences: list[int] = field(default_factory=list)
    em_dashes: int = 0
    headings: list[str] = field(default_factory=list)

    @property
    def score(self) -> int:
        return sum(h.weight for h in self.hits)

    @property
    def per_1k(self) -> float:
        return round(self.score / self.words * 1000, 2) if self.words else 0.0

    def burstiness(self) -> float:
        """Coefficient of variation of sentence length.

        Low values mean uniform cadence, which is the structural tell. This is
        a crude proxy: it says nothing about whether the prose is any good.
        """
        if len(self.sentences) < 5:
            return 0.0
        mean = sum(self.sentences) / len(self.sentences)
        if not mean:
            return 0.0
        var = sum((n - mean) ** 2 for n in self.sentences) / len(self.sentences)
        return round((var**0.5) / mean, 3)


def strip_non_prose(text: str) -> str:
    """Blank out fenced code and inline code so identifiers are not scanned."""
    out, fenced = [], False
    for line in text.splitlines():
        if FENCE.match(line.strip()):
            fenced = not fenced
            out.append("")
            continue
        out.append("" if fenced else INLINE_CODE.sub(" ", line))
    return "\n".join(out)


def title_case_headings(headings: list[str]) -> list[str]:
    """Flag headings in Title Case, which is a documented formatting tell.

    A heading counts only if it has at least three words that could be lower
    case and nearly all of them are capitalised. Proper nouns make this noisy,
    which is why it is reported but weighted low.
    """
    flagged = []
    for heading in headings:
        words = [w for w in re.findall(r"[A-Za-z][A-Za-z'-]*", heading) if len(w) > 3]
        if len(words) < 3:
            continue
        if any(w in PROPER_NOUNS for w in words):
            continue
        capitalised = sum(1 for w in words if w[0].isupper())
        if capitalised == len(words):
            flagged.append(heading)
    return flagged


def scan(path: Path) -> FileReport | None:
    try:
        raw = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    rel = str(path.relative_to(ROOT))
    prose = strip_non_prose(raw)
    report = FileReport(path=rel)

    heading_texts: list[str] = []
    for number, line in enumerate(prose.splitlines(), start=1):
        stripped = line.strip()
        if not stripped:
            continue
        heading = HEADING.match(line)
        if heading:
            heading_texts.append(heading.group(2))
            continue
        if TABLE_ROW.match(line):
            # Table cells are labels, not sentences; scan them for words only.
            pass

        report.prose_lines += 1
        report.words += len(re.findall(r"[A-Za-z][A-Za-z'-]*", stripped))
        report.em_dashes += stripped.count("—")

        body = MD_LINK.sub(r"\1", stripped)

        for table, kind in (
            (LEXICAL, "lexical"),
            (HEDGES, "hedge"),
            (TRANSITIONS, "transition"),
            (WEASEL, "weasel"),
            (OPENERS, "opener"),
        ):
            if kind == "opener" and heading:
                continue
            for pattern, weight in table.items():
                if re.search(pattern, body, re.I if kind != "opener" else 0):
                    report.hits.append(Hit(rel, number, kind, stripped, weight))

        for pattern in NEGATIVE_PARALLELISM:
            if pattern.search(body):
                report.hits.append(Hit(rel, number, "negative-parallelism", stripped, 3))
                break

        if TRAILING_PARTICIPLE.search(body):
            report.hits.append(Hit(rel, number, "trailing-participle", stripped, 3))

        # Bullet and table prose counts toward cadence: excluding it made a
        # bullet-heavy changelog report a burstiness of exactly zero.
        for sentence in SENTENCE_SPLIT.split(body):
            words = re.findall(r"[A-Za-z][A-Za-z'-]*", sentence)
            if len(words) >= 3:
                report.sentences.append(len(words))

    for heading in title_case_headings(heading_texts):
        report.hits.append(Hit(rel, 0, "title-case-heading", heading, 1))
    report.headings = heading_texts
    return report


def collect() -> list[FileReport]:
    reports = []
    for path in sorted(ROOT.rglob("*.md")):
        if any(part in SKIP_DIRS for part in path.relative_to(ROOT).parts):
            continue
        if path.name in SKIP_PARTS:
            continue
        report = scan(path)
        if report:
            reports.append(report)
    return reports


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="emit JSON")
    parser.add_argument(
        "--limit",
        type=float,
        default=None,
        help="fail when a file scores above this many weighted hits per 1000 words",
    )
    parser.add_argument("--details", action="store_true", help="list every hit")
    args = parser.parse_args(argv)

    reports = collect()
    total_score = sum(r.score for r in reports)
    total_words = sum(r.words for r in reports)

    if args.json:
        print(
            json.dumps(
                {
                    "files": [
                        {
                            "path": r.path,
                            "words": r.words,
                            "score": r.score,
                            "per_1k": r.per_1k,
                            "burstiness": r.burstiness(),
                            "em_dashes": r.em_dashes,
                            "hits": [h.as_dict() for h in r.hits],
                        }
                        for r in sorted(reports, key=lambda x: -x.per_1k)
                    ],
                    "total_score": total_score,
                    "total_words": total_words,
                    "per_1k": round(total_score / total_words * 1000, 2) if total_words else 0.0,
                },
                indent=2,
            )
        )
        return 0

    print(f"scanned {len(reports)} markdown files, {total_words:,} words of prose\n")
    header = f"{'file':44s} {'words':>6s} {'score':>6s} {'/1k':>6s} {'burst':>6s} {'—':>4s}"
    print(header)
    print("-" * len(header))
    for r in sorted(reports, key=lambda x: -x.per_1k):
        if r.score == 0 and r.words < 200:
            continue
        print(f"{r.path[:44]:44s} {r.words:6d} {r.score:6d} {r.per_1k:6.2f} {r.burstiness():6.2f} {r.em_dashes:4d}")

    by_kind: dict[str, int] = {}
    for r in reports:
        for hit in r.hits:
            by_kind[hit.kind] = by_kind.get(hit.kind, 0) + 1
    if by_kind:
        print("\nby kind:")
        for kind, count in sorted(by_kind.items(), key=lambda kv: -kv[1]):
            print(f"  {kind:22s} {count}")

    overall = round(total_score / total_words * 1000, 2) if total_words else 0.0
    print(f"\noverall: {total_score} weighted hits over {total_words:,} words = {overall}/1k")

    if args.details:
        print("\ndetails:")
        for r in reports:
            for hit in r.hits:
                where = f"{r.path}:{hit.line}" if hit.line else r.path
                print(f"  [{hit.kind}] {where}  {hit.text}")

    if args.limit is not None:
        over = [r for r in reports if r.per_1k > args.limit]
        if over:
            print(f"\nFAIL: {len(over)} file(s) above {args.limit}/1k")
            for r in over:
                print(f"  {r.path}: {r.per_1k}/1k")
            return 1
        print(f"\nok: every file at or below {args.limit}/1k")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
