#!/usr/bin/env python3
"""Create a reusable AlphaEvolve task from a Studio template."""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import tempfile
from pathlib import Path

import studio_workspace

HERE = studio_workspace.root()
TEMPLATE_ROOT = HERE / "templates"


def available_templates(template_root: Path = TEMPLATE_ROOT) -> dict[str, Path]:
    """Discover valid templates and expose CLI-friendly hyphenated names."""
    found: dict[str, Path] = {}
    if not template_root.is_dir():
        return found
    for path in sorted(template_root.iterdir()):
        if not path.is_dir() or not (path / "program.py").is_file() or not (path / "task.yaml").is_file():
            continue
        name = path.name.replace("_", "-")
        found[name] = path
    return found


def _set_task_name(task_yaml: Path, name: str) -> None:
    text = task_yaml.read_text(encoding="utf-8")
    updated, count = re.subn(
        r"(?m)^name:[ \t]*.*$",
        "name: " + json.dumps(name),
        text,
        count=1,
    )
    if count != 1:
        raise ValueError(f"Template task.yaml must contain exactly one top-level name: {task_yaml}")
    task_yaml.write_text(updated, encoding="utf-8")


def _set_readme_title(readme: Path, name: str) -> None:
    if not readme.is_file():
        return
    text = readme.read_text(encoding="utf-8")
    lines = text.splitlines(keepends=True)
    if lines and lines[0].startswith("# "):
        title = name.replace("_", " ").replace("-", " ").title()
        line_ending = "\r\n" if lines[0].endswith("\r\n") else "\n" if lines[0].endswith("\n") else ""
        lines[0] = f"# {title}{line_ending}"
        readme.write_text("".join(lines), encoding="utf-8")


def create_task(
    name: str,
    task_type: str = "python",
    output_dir: Path | str = HERE / "tasks",
    *,
    dry_run: bool = False,
    template_root: Path = TEMPLATE_ROOT,
) -> Path:
    """Create a task atomically without replacing an existing directory."""
    if not re.fullmatch(r"[A-Za-z0-9_-]+", name):
        raise ValueError("Task name may contain only letters, numbers, underscores and hyphens.")

    templates = available_templates(template_root)
    if task_type not in templates:
        choices = ", ".join(sorted(templates)) or "(none available)"
        raise ValueError(f"Unknown task type {task_type!r}. Available types: {choices}")

    parent = Path(output_dir).expanduser().resolve()
    destination = parent / name
    if destination.exists() or destination.is_symlink():
        raise FileExistsError(f"Destination already exists: {destination}")

    if dry_run:
        return destination

    parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".alphaevolve-staging-", dir=parent) as staging_root:
        staging = Path(staging_root) / name
        shutil.copytree(templates[task_type], staging)
        _set_task_name(staging / "task.yaml", name)
        _set_readme_title(staging / "README.md", name)
        if not (staging / "program.py").is_file():
            raise ValueError("Template is missing program.py.")
        if not (staging / "task.yaml").is_file():
            raise ValueError("Template is missing task.yaml.")
        if os.path.lexists(destination):
            raise FileExistsError(f"Destination already exists: {destination}")
        try:
            os.rename(staging, destination)
        except FileExistsError as exc:
            raise FileExistsError(f"Destination already exists: {destination}") from exc
    return destination


def main(argv: list[str] | None = None) -> int:
    templates = available_templates()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name", help="Task folder name, for example tuning_demo")
    parser.add_argument(
        "--type",
        choices=sorted(templates),
        default="python",
        help="Template type (discovered from templates/)",
    )
    parser.add_argument("--dir", type=Path, default=HERE / "tasks", help="Output folder (default: tasks/)")
    parser.add_argument("--dry-run", action="store_true", help="Show the destination without writing files")
    args = parser.parse_args(argv)

    try:
        destination = create_task(args.name, args.type, args.dir, dry_run=args.dry_run)
    except (ValueError, FileExistsError, OSError) as exc:
        raise SystemExit(str(exc)) from exc

    if args.dry_run:
        print(f"Would create {destination} from template '{args.type}'.")
    else:
        print(destination)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
