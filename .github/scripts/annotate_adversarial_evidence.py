#!/usr/bin/env python3
"""Record which cell an adversarial evidence report came from.

The harness report says which backend contained the attacks and, for Docker,
which image and which engine it ran on. This adds what only the runner knows:
the cell's runner image, the kernel and the daemon's configuration. A committed
report then says what it covers, and cannot be read as covering more.

The report is rewritten in place, with the same formatting the harness uses.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

SCHEMA = "studio.adversarial-evidence/v1"
NOT_RECORDED = "not recorded"

#: The ``docker info --format '{{json .}}'`` keys kept in the report, and the
#: name each is recorded under.
DAEMON_FIELDS = {
    "KernelVersion": "kernel",
    "OperatingSystem": "operatingSystem",
    "Architecture": "architecture",
    "Driver": "storageDriver",
    "CgroupDriver": "cgroupDriver",
    "CgroupVersion": "cgroupVersion",
    "SecurityOptions": "securityOptions",
}


def _text(value: Any) -> str:
    if value is None:
        return NOT_RECORDED
    if isinstance(value, list):
        return ", ".join(str(item) for item in value) or NOT_RECORDED
    return str(value).strip() or NOT_RECORDED


def environment_from(cell: str, image_os: str, image_version: str, docker_info: Any) -> dict[str, str]:
    """The cell's environment: its runner image, kernel and daemon settings."""
    info = docker_info if isinstance(docker_info, dict) else {}
    environment = {"cell": cell, "runnerImage": _text(f"{image_os} {image_version}")}
    for key, name in DAEMON_FIELDS.items():
        environment[name] = _text(info.get(key))
    return environment


def annotate(report: dict[str, Any], environment: dict[str, str]) -> dict[str, Any]:
    """Return ``report`` with its ``environment`` section."""
    return {**report, "environment": environment}


def _read_json(path: str | None) -> Any:
    if not path:
        return None
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence", help="the report the harness wrote")
    parser.add_argument("--cell", required=True, help="the matrix cell, for example ubuntu-24.04")
    parser.add_argument("--image-os", default="", help="the runner's ImageOS")
    parser.add_argument("--image-version", default="", help="the runner's ImageVersion")
    parser.add_argument("--docker-info-file", help="the output of docker info --format '{{json .}}'")
    arguments = parser.parse_args(argv)

    path = Path(arguments.evidence)
    try:
        report = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        print(f"no evidence report to annotate: {error}", file=sys.stderr)
        return 2
    if not isinstance(report, dict) or report.get("schema") != SCHEMA:
        print(f"{path} is not a {SCHEMA} report", file=sys.stderr)
        return 2
    environment = environment_from(
        arguments.cell,
        arguments.image_os,
        arguments.image_version,
        _read_json(arguments.docker_info_file),
    )
    path.write_text(json.dumps(annotate(report, environment), indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(
        f"recorded cell {environment['cell']}: runner image {environment['runnerImage']}, "
        f"kernel {environment['kernel']}, storage driver {environment['storageDriver']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
