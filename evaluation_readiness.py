#!/usr/bin/env python3
"""Central, fail-closed readiness gate for candidate execution.

The two readiness booleans below are deliberately false until the root-cause
trusted-scoring design and adversarial isolation tests have actually passed.
A parser delimiter change is not sufficient evidence to change either flag.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import sys
from typing import Any

# Gate owners must update these only with documented evidence and passing tests.
TRUSTED_TASK_SCORER_READY = False
DOCKER_ADVERSARIAL_INTEGRATION_PASSED = False


def _official_repo_path(repo: str | Path | None = None) -> Path | None:
    configured = str(repo) if repo is not None else os.environ.get("ALPHAEVOLVE_REPO")
    if not configured or not configured.strip():
        return None
    try:
        return Path(configured).expanduser().resolve()
    except (OSError, RuntimeError):
        return None


def current_readiness(repo: str | Path | None = None) -> dict[str, Any]:
    """Return read-only local execution gates; this does not probe Docker."""
    official_repo = _official_repo_path(repo)
    official_runner_found = bool(official_repo and (official_repo / "src" / "run.py").is_file())
    docker_cli_found = shutil.which("docker") is not None

    gates = [
        {
            "id": "trusted-scoring",
            "label": "Independent trusted scorer",
            "passed": TRUSTED_TASK_SCORER_READY,
            "status": "ready" if TRUSTED_TASK_SCORER_READY else "blocked",
            "detail": (
                "Task output is independently rescored outside candidate execution."
                if TRUSTED_TASK_SCORER_READY
                else "Not implemented: candidate-controlled score output is not an authoritative result channel."
            ),
        },
        {
            "id": "isolation-integration",
            "label": "Adversarial isolation integration tests",
            "passed": DOCKER_ADVERSARIAL_INTEGRATION_PASSED,
            "status": "ready" if DOCKER_ADVERSARIAL_INTEGRATION_PASSED else "blocked",
            "detail": (
                "The actual configured isolation path passed the required adversarial tests."
                if DOCKER_ADVERSARIAL_INTEGRATION_PASSED
                else "Not passed: Docker-backed adversarial integration tests are required before candidate execution."
            ),
        },
    ]
    if not docker_cli_found:
        gates.append({
            "id": "docker-runtime",
            "label": "Docker runtime availability",
            "passed": False,
            "status": "missing",
            "detail": "Docker CLI was not found on this server's PATH; no Docker daemon probe was performed.",
        })
    if not official_runner_found:
        gates.append({
            "id": "official-runner",
            "label": "Separate AlphaEvolve checkout",
            "passed": False,
            "status": "not-configured",
            "detail": "Set ALPHAEVOLVE_REPO in the local server/terminal environment; the upstream checkout is separate.",
        })

    execution_allowed = (
        TRUSTED_TASK_SCORER_READY
        and DOCKER_ADVERSARIAL_INTEGRATION_PASSED
        and docker_cli_found
        and official_runner_found
    )
    return {
        "executionAllowed": execution_allowed,
        "mode": "gated-local-evolution",
        "gates": gates,
        "modelApi": {
            "enabledByDefault": False,
            "perRunConsentFlag": "--allow-paid-model-calls",
            "consentIsSpendingCap": False,
            "secretFlow": "The existing local terminal wrapper prompts with hidden input; browser and Java REST clients never receive the key.",
        },
        "providerCallsMade": False,
        "dockerDaemonProbed": False,
    }


def _format_blockers(readiness: dict[str, Any]) -> str:
    blockers = [gate for gate in readiness["gates"] if not gate["passed"]]
    if not blockers:
        return "All configured readiness gates passed."
    return "\n".join("- " + gate["label"] + ": " + gate["detail"] for gate in blockers)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", help="Optional separate AlphaEvolve checkout")
    parser.add_argument("--json", action="store_true", help="Emit machine-readable readiness JSON")
    parser.add_argument("--require-ready", action="store_true", help="Exit non-zero unless candidate execution gates pass")
    args = parser.parse_args(argv)

    readiness = current_readiness(args.repo)
    if args.json:
        print(json.dumps(readiness, indent=2))
    elif args.require_ready and not readiness["executionAllowed"]:
        print("Candidate execution is blocked by the local readiness gate:", file=sys.stderr)
        print(_format_blockers(readiness), file=sys.stderr)
    else:
        print("Candidate execution: " + ("READY" if readiness["executionAllowed"] else "BLOCKED"))
        print(_format_blockers(readiness))
        print("The API key is never sent through the browser or Java REST API.")
        print("Live model calls still require per-run consent; that flag is not a spending cap.")

    if args.require_ready and not readiness["executionAllowed"]:
        return 3
    return 0 if (readiness["executionAllowed"] or not args.require_ready) else 3


if __name__ == "__main__":
    raise SystemExit(main())
