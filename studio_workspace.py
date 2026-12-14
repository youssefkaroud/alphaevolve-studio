#!/usr/bin/env python3
"""Find the Studio checkout a command works in.

A checkout is found in one of three ways, in this order.

* ``ALPHAEVOLVE_STUDIO_ROOT`` names it.
* The command runs from a checkout: ``studio.py`` and its neighbours live in
  one. This covers ``python3 studio.py`` and ``pip install -e .``.
* The command is an installed copy, in ``site-packages``, and the caller
  stands in or under a checkout. The first directory at or above the working
  directory that holds ``studio.py``, ``tasks/`` and ``templates/`` is used.

The third case is what lets ``pipx install git+https://github.com/youssefkaroud/alphaevolve-studio``
be run once and then used in any checkout. An installed copy ships no tasks
and no templates, so without it every catalogue command would find nothing
and say so quietly.
"""

from __future__ import annotations

import os
from pathlib import Path

#: The environment variable that names the checkout explicitly.
ROOT_ENV = "ALPHAEVOLVE_STUDIO_ROOT"


def is_checkout(path: Path) -> bool:
    """Return True when ``path`` is the root of a Studio checkout."""
    return (path / "studio.py").is_file() and (path / "tasks").is_dir() and (path / "templates").is_dir()


def root(start: Path | str | None = None) -> Path:
    """Return the checkout to read tasks, templates and evidence from.

    ``start`` replaces the working directory in the search; it exists for
    callers that already know where the user is looking.
    """
    configured = os.environ.get(ROOT_ENV, "").strip()
    if configured:
        return Path(configured).expanduser().resolve()
    here = Path(__file__).resolve().parent
    if is_checkout(here):
        return here
    try:
        begin = Path(start).expanduser().resolve() if start is not None else Path.cwd().resolve()
    except OSError:
        return here
    for candidate in (begin, *begin.parents):
        if is_checkout(candidate):
            return candidate
    return here
