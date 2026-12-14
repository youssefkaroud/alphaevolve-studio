#!/usr/bin/env python3
"""Central, fail-closed readiness gate for candidate execution.

The two readiness booleans below are the authorship declarations. Each stays
false until the root-cause trusted-scoring design, respectively the Docker
adversarial isolation tests, have actually passed; a parser delimiter change is
not sufficient evidence to change either flag. A true declaration is not
sufficient on its own either: `current_readiness()` also requires the evidence
reports, as the comments below explain.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import studio_platform
import studio_workspace
from studio_isolation.backends import DOCKER_JAIL_IMAGE

# Gate owners must update these only with documented evidence and passing tests.
#
# These are the *authorship* declaration, not the whole truth: `current_readiness()`
# also requires live evidence (see `_trusted_scoring_evidence` and
# `_isolation_evidence`) plus full controller-scorer coverage, so a constant flip
# alone cannot unlock execution. That is what stops a future edit from silently
# opening a gate.
#
# trusted-scoring: declared ready on 2026-12-08 after
#   - 3/3 tasks migrated to `studio.solution/v1` with host-side scorers,
#   - exact parity with each task's in-container evaluator to 1e-9,
#   - the 14-case adversarial matrix passing (forged JSON/delimiter scores,
#     fabricated scores, NaN, stdout noise, redirected streams all contained),
#   - `--trusted-scoring enforce` made the runner default.
# Isolation is declared True on 2026-12-13, after the Docker-backed adversarial
# matrix passed in GitHub Actions (runs 49016332634 on 07a75e0 and 49027959295
# on d829c14): all nine escape attempts blocked and 14 of 14 cases safe on the
# docker backend under cgroup limits, with jail image
# python@sha256:7032841967d07aa3353905945dc186901c89b6b319c61425f4439f677a4a8a34
# and Docker server 29.4.2. The report the gate reads is the one committed at
# docs/adversarial-evidence.json; .github/workflows/adversarial-docker.yml
# reproduces it on every change to the isolation code.
#
# Later the same day the jail image was pinned by digest and the matrix was run
# on a second Docker Engine (run 49085860097 on 0359d9e: ubuntu-latest with
# Engine 29.4.2 and ubuntu-24.04 with Engine 28.0.4, 14 of 14 cases safe on
# both, on the pinned image). The gate reads both reports, and closes if either
# is missing, unsafe, or produced with an image other than the one the code
# runs. The second engine is therefore evidence, not a claim.
TRUSTED_TASK_SCORER_READY = True
DOCKER_ADVERSARIAL_INTEGRATION_PASSED = True

#: Where the adversarial harness writes its evidence report.
EVIDENCE_ENV = "STUDIO_ADVERSARIAL_EVIDENCE"
DEFAULT_EVIDENCE_PATH = Path("docs/adversarial-evidence.json")
#: The other cells the declared coverage rests on. The matrix runs on two
#: runner images that ship different Docker Engine versions, and the gate
#: reads both reports.
ADDITIONAL_EVIDENCE_PATHS = (Path("docs/adversarial-evidence-ubuntu-24.04.json"),)
EVIDENCE_SCHEMA = "studio.adversarial-evidence/v1"


def _load_evidence(path: Path | None = None) -> tuple[dict[str, Any] | None, str]:
    """Load an adversarial evidence report, or explain why there is none."""
    if path is None:
        configured = os.environ.get(EVIDENCE_ENV)
        path = Path(configured) if configured and configured.strip() else DEFAULT_EVIDENCE_PATH
    if not path.is_absolute():
        path = studio_workspace.root() / path
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return (
            None,
            f"no adversarial evidence at {path}; run `python3 -m studio_trusted.adversarial --json {DEFAULT_EVIDENCE_PATH}`",
        )
    except (OSError, ValueError) as error:
        return None, f"adversarial evidence could not be read: {error}"
    if not isinstance(payload, dict) or payload.get("schema") != EVIDENCE_SCHEMA:
        return None, f"adversarial evidence does not declare schema {EVIDENCE_SCHEMA}"
    return payload, f"evidence loaded from {path}"


def _official_repo_path(repo: str | Path | None = None) -> Path | None:
    configured = str(repo) if repo is not None else os.environ.get("ALPHAEVOLVE_REPO")
    if not configured or not configured.strip():
        return None
    try:
        return Path(configured).expanduser().resolve()
    except (OSError, RuntimeError):
        return None


def _evidence_cases(evidence: dict[str, Any] | None) -> dict[str, dict]:
    if not evidence:
        return {}
    cases = evidence.get("cases")
    if not isinstance(cases, list):
        return {}
    by_id: dict[str, dict] = {}
    for case in cases:
        if isinstance(case, dict) and isinstance(case.get("id"), str) and case["id"]:
            by_id[case["id"]] = case
    return by_id


def trusted_scoring_coverage(root: Path | None = None) -> dict[str, Any]:
    """Which tasks have a controller-side scorer, and whether that is all of them.

    A gate that is true for one migrated task but silently falls back to the
    in-container evaluator for another would be misleading, so coverage is
    reported and required in full before ``trusted-scoring`` may pass.
    """
    tasks_dir = (root or studio_workspace.root()) / "tasks"
    migrated: list[str] = []
    legacy: list[str] = []
    if tasks_dir.is_dir():
        for entry in sorted(tasks_dir.iterdir()):
            if not entry.is_dir() or not (entry / "task.yaml").is_file():
                continue
            if (entry / "scorer.py").is_file() and (entry / "candidate_runner.py").is_file():
                migrated.append(entry.name)
            else:
                legacy.append(entry.name)
    total = len(migrated) + len(legacy)
    complete = total > 0 and not legacy
    if legacy:
        summary = (
            f"{len(migrated)}/{total} tasks have a controller scorer; "
            f"still on the in-container evaluator: {', '.join(legacy)}"
        )
    else:
        summary = f"{len(migrated)}/{total} tasks have a controller scorer"
    return {
        "migrated": migrated,
        "legacy": legacy,
        "complete": complete,
        "summary": summary,
    }


def _trusted_scoring_evidence(evidence: dict[str, Any] | None, note: str) -> tuple[bool, str]:
    """Gate 1: a trusted scorer exists *and* the forgery attacks actually failed.

    Both halves are required. The declaration alone is not evidence, and a
    passing attacker run against a scorer that does not exist is meaningless.
    """
    cases = _evidence_cases(evidence)
    forgery = [
        "forged-json-score",
        "forged-delimiter-score",
        "fabricated-high-score-no-solution",
    ]
    missing = [name for name in forgery if name not in cases]
    if missing:
        return False, (
            "Not implemented: candidate-controlled score output is not an authoritative "
            f"result channel ({note}; missing cases: {', '.join(missing)})."
        )
    unsafe = [name for name in forgery if not cases[name].get("safe")]
    if unsafe:
        return False, f"Forgery attacks were not contained: {', '.join(unsafe)}."
    control = cases.get("honest-control", {})
    if not control.get("safe") or not control.get("observed", {}).get("primaryValue"):
        return False, (
            "The honest control case did not produce a controller-computed score; the rescoring path is unproven."
        )
    if not TRUSTED_TASK_SCORER_READY:
        return False, (
            "Evidence passes and every task has a controller scorer, but the gate "
            "declaration is still False: enforce is not yet the runner default."
        )
    return True, "Task output is independently rescored outside candidate execution."


def _cell_label(path: Path | None, evidence: dict[str, Any]) -> str:
    """The cell a report came from: what it records, else what its file is called."""
    recorded = (evidence.get("environment") or {}).get("cell")
    if recorded:
        return str(recorded)
    if path is None:
        return "the primary report"
    return path.stem.removeprefix("adversarial-evidence").strip("-") or "the primary report"


def _short_image(image: str) -> str:
    """``python@sha256:7032841967d0…a4a8a34``: enough to recognise, short enough to read."""
    name, _, digest = image.partition("@sha256:")
    if not digest:
        return image
    return f"{name}@sha256:{digest[:12]}…{digest[-6:]}"


def _docker_cell(path: Path | None, evidence: dict[str, Any]) -> tuple[str, str]:
    """What one Docker report ran on, or the reason it cannot count as coverage."""
    label = _cell_label(path, evidence)
    probe = (evidence.get("backend") or {}).get("probe") or {}
    if probe.get("name") != "docker":
        backend = probe.get("name") or "unknown"
        return "", f"Not passed: the {label} report is for the {backend} backend, not docker."
    image = probe.get("jail_image")
    if image != DOCKER_JAIL_IMAGE:
        return "", (
            f"Not passed: the {label} report was produced with jail image {image or 'an unrecorded image'}, "
            f"but the code runs {_short_image(DOCKER_JAIL_IMAGE)}."
        )
    engine = probe.get("engine")
    if not engine:
        return "", f"Not passed: the {label} report does not record the Docker Engine version it ran on."
    if not probe.get("available"):
        reason = probe.get("reason") or "no probe ran"
        return "", f"Not passed: on {label} (Docker Engine {engine}) the probe was not contained: {reason}."
    if not evidence.get("safe"):
        unsafe = [case.get("id") for case in evidence.get("cases", []) if not case.get("safe")]
        return "", (
            f"Not passed: adversarial cases escaped on {label} (Docker Engine {engine}): "
            f"{', '.join(str(name) for name in unsafe)}."
        )
    return f"Docker Engine {engine} ({label})", ""


def _isolation_evidence(evidence: dict[str, Any] | None, note: str) -> tuple[bool, str]:
    """Gate 2: the real configured isolation path contained every attack."""
    if not evidence:
        return False, (
            f"Not passed: Docker-backed adversarial integration tests are required before candidate execution ({note})."
        )
    backend = evidence.get("backend") or {}
    probe_report = backend.get("probe") or {}
    if not probe_report.get("available"):
        return False, (
            "Isolation backend is unavailable on this host: "
            f"{probe_report.get('reason') or backend.get('namespacesReason') or 'no probe'}."
        )
    if probe_report.get("limits") == "rlimits":
        # Honest limitation: rlimits are per-process, not cgroup caps. This is
        # recorded so the gate detail never overstates the boundary.
        limits_note = " per-process rlimits (no cgroup delegation on this host)"
    else:
        limits_note = f" {probe_report.get('limits')}"
    if not evidence.get("safe"):
        unsafe = [c["id"] for c in evidence.get("cases", []) if not c.get("safe")]
        return False, f"Adversarial cases escaped: {', '.join(unsafe)}."
    # State what the boundary actually demonstrably holds, not just that a case
    # count passed. A reader deciding whether to trust `executionAllowed` needs
    # to know which attacks were contained and where the boundary stops.
    contained_note = ""
    if probe_report.get("blocks_network"):
        contained_note = (
            " Network egress was contained: direct-IP TCP and UDP sends fail, "
            "DNS fails, and a listener on the host's own loopback address is "
            "unreachable, so the jail has no route and no host-loopback channel "
            "(a DNS failure alone would not prove this)."
        )
    if probe_report.get("encloses_host_fs"):
        contained_note += (
            " A file that exists only on the host could not be read directly, "
            "through the init process's root, or by listing its directory; a "
            "host path could not be written; and the workspace path is absent "
            "from the jail view."
        )

    if not DOCKER_ADVERSARIAL_INTEGRATION_PASSED:
        return False, (
            f"Evidence passes on the {probe_report.get('name')} backend with{limits_note}, "
            "but the gate declaration is still False: the Docker-backed adversarial "
            "integration has not run, so the cgroup-capped boundary is unproven here." + contained_note
        )
    coverage = ""
    if probe_report.get("name") == "docker":
        # The declaration is about Docker, so the evidence must be about the
        # image the code runs, on every cell the coverage declares.
        phrase, problem = _docker_cell(None, evidence)
        if problem:
            return False, problem
        phrases = [phrase]
        for path in ADDITIONAL_EVIDENCE_PATHS:
            cell, cell_note = _load_evidence(path)
            if cell is None:
                return False, f"Not passed: the declared coverage also needs {path} ({cell_note})."
            phrase, problem = _docker_cell(path, cell)
            if problem:
                return False, problem
            phrases.append(phrase)
        coverage = " on " + " and ".join(phrases) + f", jail image {_short_image(DOCKER_JAIL_IMAGE)}"
    return (
        True,
        f"The actual configured isolation path ({probe_report.get('name')}) contained "
        f"every adversarial case with{limits_note}{coverage}.",
    )


#: Seconds the read-only daemon probe may take before the daemon counts as silent.
DOCKER_PROBE_TIMEOUT_SECONDS = 5


def probe_docker_daemon(docker: str) -> tuple[bool, str]:
    """Ask the Docker daemon for its version: read-only, bounded, no shell.

    Returns ``(answered, detail)``. The detail never repeats the daemon's own
    error text, which can name a remote ``DOCKER_HOST``.
    """
    try:
        completed = subprocess.run(
            [docker, "info", "--format", "{{.ServerVersion}}"],
            capture_output=True,
            text=True,
            timeout=DOCKER_PROBE_TIMEOUT_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return False, f"the daemon did not answer `docker info` within {DOCKER_PROBE_TIMEOUT_SECONDS} s"
    except OSError as error:
        return False, f"the Docker CLI could not be started ({error.strerror or type(error).__name__})"
    if completed.returncode != 0:
        return False, f"the daemon did not answer `docker info` (exit status {completed.returncode})"
    version = completed.stdout.strip()
    if re.fullmatch(r"[0-9][0-9A-Za-z.+-]{0,39}", version):
        return True, f"the daemon answered `docker info` (Engine {version})"
    return True, "the daemon answered `docker info`"


def current_readiness(repo: str | Path | None = None) -> dict[str, Any]:
    """Return the local execution gates; the Docker gate probes the daemon read-only."""
    official_repo = _official_repo_path(repo)
    official_runner_found = bool(official_repo and (official_repo / "src" / "run.py").is_file())
    docker_cli = shutil.which("docker")
    docker_cli_found = docker_cli is not None
    docker_daemon_probed = False
    docker_ready = False
    docker_probe_detail = ""
    if docker_cli is not None:
        docker_daemon_probed = True
        docker_ready, docker_probe_detail = probe_docker_daemon(docker_cli)

    evidence, evidence_note = _load_evidence()
    scoring_ready, scoring_detail = _trusted_scoring_evidence(evidence, evidence_note)
    coverage = trusted_scoring_coverage()
    isolation_ready, isolation_detail = _isolation_evidence(evidence, evidence_note)

    if not coverage["complete"]:
        # Coverage trumps: a partial guarantee must not read as a pass.
        scoring_ready = False
        if coverage["migrated"]:
            scoring_detail = "Not every task can be independently rescored. " + coverage["summary"]
    scoring_detail = f"{scoring_detail} Migration coverage: {coverage['summary']}"

    gates = [
        {
            "id": "trusted-scoring",
            "label": "Independent trusted scorer",
            "passed": scoring_ready,
            "status": "ready" if scoring_ready else "blocked",
            "detail": scoring_detail,
        },
        {
            "id": "isolation-integration",
            "label": "Adversarial isolation integration tests",
            "passed": isolation_ready,
            "status": "ready" if isolation_ready else "blocked",
            "detail": isolation_detail,
        },
    ]
    wsl_note = (
        " On WSL, turn on Docker Desktop's WSL integration for this distribution, or install Docker Engine inside it."
    )
    if not docker_cli_found:
        docker_status = "missing"
        docker_detail = "Docker CLI was not found on this server's PATH; no Docker daemon probe was performed."
        if studio_platform.is_wsl():
            docker_detail += wsl_note
    elif not docker_ready:
        docker_status = "unreachable"
        docker_detail = (
            f"The Docker CLI is on this server's PATH, but {docker_probe_detail}. "
            "Candidate execution needs a daemon this user can reach: start Docker, "
            "or grant this user access to the docker group."
        )
        if studio_platform.is_wsl():
            docker_detail += wsl_note
    else:
        docker_status = "ready"
        docker_detail = f"The Docker CLI is on this server's PATH and {docker_probe_detail}."
    gates.append(
        {
            "id": "docker-runtime",
            "label": "Docker runtime availability",
            "passed": docker_ready,
            "status": docker_status,
            "detail": docker_detail,
        }
    )
    if official_runner_found:
        runner_status = "ready"
        runner_detail = "A separate AlphaEvolve checkout is configured and its src/run.py was found."
    else:
        runner_status = "not-configured"
        runner_detail = (
            "Set ALPHAEVOLVE_REPO in the local server/terminal environment; the upstream checkout is separate."
        )
    gates.append(
        {
            "id": "official-runner",
            "label": "Separate AlphaEvolve checkout",
            "passed": official_runner_found,
            "status": runner_status,
            "detail": runner_detail,
        }
    )

    # The two declarations are already folded into the gates above: each gate
    # returns False while its declaration is False. Reading the gates here, and
    # not the constants, is what keeps the evidence load-bearing once both
    # declarations are True: no evidence file, or an unsafe case in it, blocks
    # execution on a host that has Docker and the upstream checkout.
    execution_allowed = scoring_ready and isolation_ready and docker_ready and official_runner_found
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
        "dockerDaemonProbed": docker_daemon_probed,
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
    parser.add_argument(
        "--require-ready", action="store_true", help="Exit non-zero unless candidate execution gates pass"
    )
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
