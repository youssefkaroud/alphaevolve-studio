"""Corpora for the five seat models: a reading list plus one slice of this repo.

Every source is free and public: Project Gutenberg texts mirrored by the
GITenberg organisation on GitHub, and the repository's own files. No model
hub, no API, no paid dataset. A seat's "mindset" is literally what it read.

Each seat gets two streams:

``books``
    General English from the seat's reading list.
``project``
    The slice of this repository that the seat is responsible for reading.
"""

from __future__ import annotations

import dataclasses
import hashlib
import re
import subprocess
from pathlib import Path

SEATS = ("conductor", "explorer", "scientist", "critic", "arbiter")

#: GITenberg repository names (https://github.com/GITenberg). The numeric
#: suffix is the Project Gutenberg ebook number.
READING_LISTS: dict[str, tuple[str, ...]] = {
    "conductor": (
        "The-Principles-of-Scientific-Management_6435",
        "Sun-Tzu-on-the-Art-of-War-The-Oldest-Military-Treatise-in-the-World_66706",
        "An-Inquiry-into-the-Nature-and-Causes-of-the-Wealth-of-Nations_3300",
    ),
    "explorer": (
        "Science-and-hypothesis_37157",
        "The-Time-Machine_35",
        "Erewhon--Or-Over-the-Range_1906",
        "Walden-and-On-The-Duty-Of-Civil-Disobedience_205",
        "The-Education-of-Henry-Adams_2044",
    ),
    "scientist": (
        "The-Logic-of-Chance-3rd-edition-An-Essay-on-the-Foundations-and-Provice-of-the-Theory-of-Prob__57359",
        "A-Treatise-on-Probability_32625",
        "The-principles-of-science-b-a-treatise-on-logic-and-scientific-method_74864",
    ),
    "critic": (
        "The-Elements-of-Style_37134",
        "The-Art-of-Public-Speaking_16317",
        "The-Republic-of-Plato_55201",
    ),
    "arbiter": (
        "On-Liberty_34901",
        "On-the-Duty-of-Civil-Disobedience_71",
        "Common-Sense_3755",
        "The-Prince_57037",
        "The-Federalist-Papers_1404",
        "Pragmatism--A-New-Name-for-Some-Old-Ways-of-Thinking_5116",
        "Mutual-Aid--A-Factor-of-Evolution_4341",
    ),
}

#: Repository files each seat reads. Patterns are relative to the repo root.
PROJECT_SLICES: dict[str, tuple[str, ...]] = {
    "conductor": (
        "README.md",
        "CONTRIBUTING.md",
        "GOVERNANCE.md",
        "SUPPORT.md",
        "SECURITY.md",
        "ACCESSIBILITY.md",
        "CHANGELOG.md",
        ".github/workflows/*.yml",
        ".github/ISSUE_TEMPLATE/*.yml",
    ),
    "explorer": (
        "docs/*.md",
        "README.md",
        "prototypes/**/*.py",
        "studio_search/*.py",
        "tasks/*/task.yaml",
    ),
    "scientist": (
        "evaluation_readiness.py",
        "studio_trusted/*.py",
        "studio_isolation/*.py",
        "docs/score-integrity-root-cause.md",
        "docs/adversarial-evidence.json",
        "docs/adversarial-evidence-ubuntu-24.04.json",
        "tests/test_studio_trusted.py",
        "tests/test_trusted_wiring.py",
        "tests/test_readiness_evidence.py",
        "tests/test_task_scorers.py",
        "tests/test_studio_isolation.py",
        "tasks/*/scorer.py",
        "tasks/*/candidate_runner.py",
    ),
    "critic": (
        "docs/*.md",
        "README.md",
        "tools/ai_style_check.py",
        "tasks/*/README.md",
        "tasks/*/program.py",
    ),
    "arbiter": (
        "studio_council/*.py",
        "docs/ai-council-and-scores.md",
        "docs/project-review.md",
        "GOVERNANCE.md",
        "CONTRIBUTING.md",
        "run_task.py",
    ),
}

#: Files deliberately kept out of every slice, so a seat meets them as new text.
HELD_OUT_FILES = ("studio_api.py", "studio.py", "docs/terminal-workbench.md")

BOOKS_BASE_URL = "https://github.com/GITenberg/{}.git"
MAX_BOOK_WORDS = 160_000
TEXT_SUFFIXES = (".txt", ".tex")


@dataclasses.dataclass(frozen=True)
class Source:
    """One corpus document with the provenance needed to reproduce it."""

    name: str
    kind: str  # "book" or "project"
    text: str
    sha256: str
    words: int
    revision: str | None = None


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def strip_gutenberg(text: str) -> str:
    """Remove the Project Gutenberg licence header and footer."""
    start = re.search(r"\*\*\* ?START OF (?:THE|THIS) PROJECT GUTENBERG EBOOK[^\n]*\*\*\*", text)
    if start:
        text = text[start.end() :]
    end = re.search(r"\*\*\* ?END OF (?:THE|THIS) PROJECT GUTENBERG EBOOK[^\n]*\*\*\*", text)
    if end:
        text = text[: end.start()]
    return text


def clean_text(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def clean_latex(text: str) -> str:
    """Flatten a LaTeX source into plain prose. Markup noise is left to the model."""
    text = re.sub(r"(?m)%.*$", "", text)
    text = re.sub(r"\\(?:begin|end)\{[^}]*\}", " ", text)
    text = re.sub(r"\\(?:label|ref|cite|footnote|includegraphics|index)\{[^}]*\}", " ", text)
    text = re.sub(r"\$[^$]*\$", " ", text)
    text = re.sub(r"\\[A-Za-z]+\*?", " ", text)
    text = text.replace("{", " ").replace("}", " ").replace("~", " ").replace("\\\\", " ")
    return clean_text(text)


def fetch_books(books_dir: str | Path, seats: tuple[str, ...] = SEATS) -> dict[str, Path]:
    """Shallow-clone every book in the reading lists that is not present yet."""
    books_dir = Path(books_dir)
    books_dir.mkdir(parents=True, exist_ok=True)
    wanted = sorted({name for seat in seats for name in READING_LISTS[seat]})
    found: dict[str, Path] = {}
    for name in wanted:
        target = books_dir / name
        if not (target / ".git").exists():
            subprocess.run(
                ["git", "clone", "--quiet", "--depth", "1", BOOKS_BASE_URL.format(name), str(target)],
                check=True,
                timeout=600,
            )
        found[name] = target
    return found


def _revision(repo: Path) -> str | None:
    try:
        completed = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return completed.stdout.strip() or None


def book_source(repo: Path, *, max_words: int = MAX_BOOK_WORDS) -> Source:
    """Read one cloned book into a cleaned :class:`Source`."""
    candidates = [
        path
        for path in repo.rglob("*")
        if path.is_file() and path.suffix in TEXT_SUFFIXES and ".git" not in path.parts and path.stat().st_size > 20_000
    ]
    if not candidates:
        raise FileNotFoundError(f"no text file in {repo}")
    path = max(candidates, key=lambda item: item.stat().st_size)
    raw = path.read_text(encoding="utf-8", errors="replace")
    text = clean_latex(raw) if path.suffix == ".tex" else clean_text(strip_gutenberg(raw))
    words = text.split()
    if len(words) > max_words:
        text = " ".join(words[:max_words])
    return Source(
        name=repo.name,
        kind="book",
        text=text,
        sha256=_sha256(text),
        words=len(text.split()),
        revision=_revision(repo),
    )


def project_sources(root: str | Path, seat: str) -> list[Source]:
    """Read the repository slice a seat is responsible for."""
    root = Path(root)
    sources: list[Source] = []
    seen: set[Path] = set()
    for pattern in PROJECT_SLICES[seat]:
        for path in sorted(root.glob(pattern)):
            if not path.is_file() or path in seen:
                continue
            relative = path.relative_to(root).as_posix()
            if relative in HELD_OUT_FILES:
                continue
            seen.add(path)
            text = path.read_text(encoding="utf-8", errors="replace").strip()
            if not text:
                continue
            marker = f"# {relative}" if path.suffix == ".py" else f"<!-- {relative} -->"
            body = f"{marker}\n{text}"
            sources.append(
                Source(name=relative, kind="project", text=body, sha256=_sha256(body), words=len(body.split()))
            )
    return sources


def build_corpus(seat: str, *, books_dir: str | Path, root: str | Path) -> tuple[list[Source], list[Source]]:
    """Return ``(books, project)`` sources for one seat."""
    if seat not in SEATS:
        raise ValueError(f"unknown seat: {seat}")
    repos = fetch_books(books_dir, (seat,))
    books = [book_source(repos[name]) for name in READING_LISTS[seat]]
    return books, project_sources(root, seat)
