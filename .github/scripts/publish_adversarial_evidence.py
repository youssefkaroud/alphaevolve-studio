#!/usr/bin/env python3
"""Publish a Docker adversarial evidence report where a blocked log host can read it.

Raw job logs are served from Azure Blob Storage, which some networks block while
``api.github.com`` stays reachable. A check run's output is served by
``api.github.com``, so this helper writes the evidence report there: a short
verdict table for a reader and the full JSON between two markers for a script.

The exit code is the verdict, so the step that calls this fails the job unless
the backend's probe was available and every case was contained. Publishing never
masks that: a failure to reach the API is reported and leaves the verdict intact.
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

BEGIN = "<!-- adversarial-evidence:begin -->"
END = "<!-- adversarial-evidence:end -->"
CHECK_NAME = "Docker adversarial evidence"
SUMMARY_LIMIT = 60_000


def verdict_for(evidence: dict[str, Any]) -> tuple[bool, str]:
    """Whether the run proves the boundary, and the sentence that says so."""
    probe = (evidence.get("backend") or {}).get("probe") or {}
    total = evidence.get("total")
    passed = evidence.get("passed")
    if not probe.get("available"):
        return False, f"The probe did not contain every escape attempt: {probe.get('reason') or 'no probe ran'}."
    if not evidence.get("safe"):
        unsafe = [case.get("id") for case in evidence.get("cases", []) if not case.get("safe")]
        return False, f"{len(unsafe)} of {total} cases escaped: {', '.join(str(name) for name in unsafe)}."
    return True, f"The probe was contained and {passed} of {total} cases were safe on the {probe.get('name')} backend."


def cell_of(evidence: dict[str, Any]) -> str:
    """The matrix cell a report came from, or an empty string."""
    return str((evidence.get("environment") or {}).get("cell") or "")


def check_name_for(evidence: dict[str, Any]) -> str:
    """One check run per cell, so that two cells never share a name."""
    cell = cell_of(evidence)
    return f"{CHECK_NAME} ({cell})" if cell else CHECK_NAME


def build_summary(evidence: dict[str, Any], image: str, docker_version: str, run_url: str) -> str:
    probe = (evidence.get("backend") or {}).get("probe") or {}
    passed, sentence = verdict_for(evidence)
    report = json.dumps(evidence, indent=2, sort_keys=True)
    findings = probe.get("findings") or {}
    attempts = ", ".join(f"`{key}` {value}" for key, value in sorted(findings.items())) or "not recorded"
    table = [
        f"**{'PASS' if passed else 'FAIL'}** — {sentence}",
        "",
        "| item | value |",
        "| :--- | :--- |",
        f"| backend requested | `{evidence.get('backend', {}).get('requested')}` |",
        f"| probe available | `{probe.get('available')}` |",
        f"| probe reason | {probe.get('reason')} |",
        f"| limits | {probe.get('limits')} |",
        f"| host filesystem hidden | `{probe.get('encloses_host_fs')}` |",
        f"| network blocked | `{probe.get('blocks_network')}` |",
        f"| probe attempts | {attempts} |",
        f"| cases safe | {evidence.get('passed')} of {evidence.get('total')} |",
        f"| jail image | `{image}` |",
        f"| docker server | {docker_version} |",
    ]
    environment = evidence.get("environment") or {}
    for label, key in (
        ("cell", "cell"),
        ("runner image", "runnerImage"),
        ("kernel", "kernel"),
        ("storage driver", "storageDriver"),
        ("cgroup version", "cgroupVersion"),
        ("security options", "securityOptions"),
    ):
        if environment.get(key):
            table.append(f"| {label} | {environment[key]} |")
    table += [
        f"| run | {run_url} |",
        "",
    ]
    summary = "\n".join([*table, BEGIN, "```json", report, "```", END])
    if len(summary) <= SUMMARY_LIMIT:
        return summary
    # The table is the part a person reads; the JSON is what a script copies.
    # If the report ever outgrows the limit, the verdict table stays and the
    # JSON is dropped rather than truncated into something that does not parse.
    return "\n".join(table) + (
        f"The evidence report is {len(report):,} characters and does not fit here; read it from the run's artifact.\n"
    )


def publish(summary: str, conclusion: str, name: str = CHECK_NAME) -> str:
    repository = os.environ["GITHUB_REPOSITORY"]
    token = os.environ["GITHUB_TOKEN"]
    payload = {
        "name": name,
        "head_sha": os.environ["GITHUB_SHA"],
        "status": "completed",
        "conclusion": conclusion,
        "output": {
            "title": name,
            "summary": summary,
        },
    }
    request = urllib.request.Request(
        f"https://api.github.com/repos/{repository}/check-runs",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            body = json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, ValueError) as error:
        return f"could not publish the check run: {type(error).__name__}: {error}"
    return str(body.get("html_url") or body.get("id") or "published")


def main(argv: list[str] | None = None) -> int:
    arguments = sys.argv[1:] if argv is None else argv
    if len(arguments) < 2:
        print(
            "usage: publish_adversarial_evidence.py EVIDENCE.json JAIL_IMAGE_DIGEST.txt [DOCKER_VERSION.txt]",
            file=sys.stderr,
        )
        return 2
    evidence_path = Path(arguments[0])
    image = Path(arguments[1]).read_text(encoding="utf-8").strip()
    docker_version = Path(arguments[2]).read_text(encoding="utf-8").strip() if len(arguments) > 2 else "not recorded"
    evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
    passed, sentence = verdict_for(evidence)
    run_url = f"{os.environ.get('GITHUB_SERVER_URL', 'https://github.com')}/{os.environ.get('GITHUB_REPOSITORY', '')}/actions/runs/{os.environ.get('GITHUB_RUN_ID', '')}"
    summary = build_summary(evidence, image, docker_version, run_url)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as handle:
            handle.write(summary + "\n")
    if os.environ.get("GITHUB_TOKEN") and os.environ.get("GITHUB_REPOSITORY"):
        print(publish(summary, "success" if passed else "failure", check_name_for(evidence)))
    else:
        print("GITHUB_TOKEN or GITHUB_REPOSITORY is absent; the evidence is in the step summary only.")
    print(("PASS: " if passed else "FAIL: ") + sentence)
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
