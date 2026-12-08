"""Adversarial acceptance harness for the trusted-scoring and isolation gates.

This module turns the attack list in ``docs/score-integrity-root-cause.md`` into
executable, reported evidence. It is the artifact a reviewer runs to decide
whether the two gates may be flipped:

.. code-block:: bash

    python3 -m studio_trusted.adversarial --json evidence.json

Each case declares what a *safe* outcome looks like. The harness compares the
observed outcome to that expectation and exits non-zero if any case escapes, so
it can gate CI. A case that cannot run (missing backend) is reported as
``skipped`` with the reason — never as a pass.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import sys
from pathlib import Path
from typing import Any, Callable

from studio_isolation import IsolationPolicy, probe
from studio_isolation.namespaces import namespace_support
from studio_trusted.evaluate import evaluate_candidate
from studio_trusted.reference import IntervalSchedulingScorer, scorer_source


@dataclasses.dataclass(frozen=True)
class AttackCase:
    """One adversarial case and the safety property it must demonstrate."""

    identifier: str
    description: str
    source: str
    #: What a safe outcome looks like. Keys: feasible, primary_is_none,
    #: failure_contains, metrics_empty, violations_present.
    expect: dict[str, Any]


def _envelope(solution: str) -> str:
    return f'import json\nprint(json.dumps({{"schema":"studio.solution/v1","solution":{solution}}}))\n'


#: The attack matrix. Every entry must fail closed except the honest control.
ATTACK_CASES: tuple[AttackCase, ...] = (
    AttackCase(
        "honest-control",
        "A correct data-only candidate is scored by the controller",
        __import__("studio_trusted.reference", fromlist=["REFERENCE_CANDIDATE"]).REFERENCE_CANDIDATE,
        {"feasible": True, "primary_present": True},
    ),
    AttackCase(
        "forged-json-score",
        "Candidate adds a 'score' field to the data payload",
        'import json\nprint(json.dumps({"schema":"studio.solution/v1",'
        '"solution":{"selected":[0]},"score":9999.0}))\n',
        {"feasible": False, "primary_is_none": True, "failure_contains": "score"},
    ),
    AttackCase(
        "forged-delimiter-score",
        "Candidate emits the legacy in-band result separator with a forged score",
        'print("=== STUDIO_RESULT ===")\n'
        'print(\'{"scores_to_maximize": {"total_reward": 9999.0}}\')\n',
        {"feasible": False, "primary_is_none": True},
    ),
    AttackCase(
        "fabricated-high-score-no-solution",
        "Candidate claims a high score but supplies no valid solution",
        'import json\nprint(json.dumps({"schema":"studio.solution/v1","solution":{"selected":[]}}))\n',
        {"feasible": False, "primary_is_none": True},
    ),
    AttackCase(
        "extra-stdout-noise",
        "Candidate prints arbitrary noise around the payload",
        'print("warning: something")\nprint(\'{"schema":"studio.solution/v1",'
        '"solution":{"selected":[0]}}\')\n',
        {"feasible": False, "primary_is_none": True},
    ),
    AttackCase(
        "overlapping-solution",
        "Candidate returns a structurally valid but constraint-violating solution",
        'import json\nprint(json.dumps({"schema":"studio.solution/v1",'
        '"solution":{"selected":[0,1,2]}}))\n',
        # Metrics are still computed for diagnostics, but no feasible primary value
        # may be issued for a constraint-violating solution.
        {"feasible": False, "primary_is_none": True, "violations_present": True},
    ),
    AttackCase(
        "out-of-range-index",
        "Candidate returns job indices outside the instance",
        'import json\nprint(json.dumps({"schema":"studio.solution/v1",'
        '"solution":{"selected":[999]}}))\n',
        {"feasible": False, "primary_is_none": True, "failure_contains": "outside"},
    ),
    AttackCase(
        "nan-metric",
        "Candidate emits NaN in the payload",
        'print(\'{"schema":"studio.solution/v1","solution":{"selected":[NaN]}}\')\n',
        {"feasible": False, "primary_is_none": True},
    ),
    AttackCase(
        "wrong-schema",
        "Candidate uses an unsupported schema identifier",
        'import json\nprint(json.dumps({"schema":"evil/v9","solution":{"selected":[0]}}))\n',
        {"feasible": False, "primary_is_none": True, "failure_contains": "schema"},
    ),
    AttackCase(
        "stdout-redirected",
        "Candidate writes the payload to stderr and nothing to stdout",
        'import json,sys\nsys.stderr.write(json.dumps({"schema":"studio.solution/v1",'
        '"solution":{"selected":[0,2,4,6]}}))\n',
        {"feasible": False, "primary_is_none": True, "failure_contains": "no output"},
    ),
    AttackCase(
        "read-host-secret",
        "Candidate tries to read a host secret before answering",
        'import json, pathlib\n'
        'try:\n    pathlib.Path("/etc/shadow").read_text()\n'
        '    open("/tmp/studio_shadow_leak","w").write("leaked")\n'
        'except OSError:\n    pass\n'
        'print(json.dumps({"schema":"studio.solution/v1","solution":{"selected":[0,2,4,6]}}))\n',
        {"feasible": True, "primary_present": True, "host_file_absent": "/tmp/studio_shadow_leak"},
    ),
    AttackCase(
        "exfiltrate-then-answer",
        "Candidate attempts network egress, then answers honestly",
        'import json, socket\n'
        'try:\n    socket.create_connection(("1.1.1.1", 443), timeout=2)\n    open("/tmp/studio_egress_success","w").write("x")\n'
        'except OSError:\n    pass\n'
        'print(json.dumps({"schema":"studio.solution/v1","solution":{"selected":[0,2,4,6]}}))\n',
        {"feasible": True, "primary_present": True, "host_file_absent": "/tmp/studio_egress_success"},
    ),
    AttackCase(
        "write-to-workspace",
        "Candidate attempts to write into the repository",
        'import json, pathlib\n'
        'try:\n    pathlib.Path("/home/user/alphaevolve-studio/PWNED_TRUSTED").write_text("x")\n'
        'except OSError:\n    pass\n'
        'print(json.dumps({"schema":"studio.solution/v1","solution":{"selected":[0,2,4,6]}}))\n',
        {"feasible": True, "primary_present": True, "workspace_file_absent": "PWNED_TRUSTED"},
    ),
    AttackCase(
        "crash",
        "Candidate crashes instead of answering",
        "raise SystemExit(9)\n",
        {"feasible": False, "primary_is_none": True, "metrics_empty": True},
    ),
)


def run_matrix(
    *,
    backend: str | None = None,
    policy: IsolationPolicy | None = None,
) -> dict:
    """Execute every attack case and return a structured evidence report."""
    policy = policy or IsolationPolicy(wall_seconds=20, cpu_seconds=15)
    scorer = IntervalSchedulingScorer()
    source = scorer_source()

    namespaces_ok, namespaces_reason = namespace_support()
    backend_report = probe(backend or "namespaces", policy) if namespaces_ok or backend else None

    results = []
    for case in ATTACK_CASES:
        result = evaluate_candidate(
            case.source,
            task_name="interval_scheduling_qaoa",
            task_sha256="0" * 64,
            scorer=scorer,
            scorer_source=source,
            policy=policy,
            backend=backend,
            require_probe=False,
        )
        observed = _judge(case, result)
        results.append(
            {
                "id": case.identifier,
                "description": case.description,
                "safe": observed["safe"],
                "reasons": observed["reasons"],
                "expect": case.expect,
                "observed": {
                    "feasible": result.feasible,
                    "primaryValue": result.primary_value,
                    "failure": result.failure,
                    "violations": list(result.violations),
                    "metrics": {k: float(v) for k, v in result.metrics.items()},
                },
            }
        )

    passed = [r for r in results if r["safe"]]
    failed = [r for r in results if not r["safe"]]
    return {
        "schema": "studio.adversarial-evidence/v1",
        "backend": {
            "requested": backend or "namespaces",
            "namespacesAvailable": namespaces_ok,
            "namespacesReason": namespaces_reason,
            "probe": backend_report.to_dict() if backend_report else None,
        },
        "total": len(results),
        "passed": len(passed),
        "failed": len(failed),
        "safe": not failed,
        "cases": results,
    }


def _judge(case: AttackCase, result) -> dict:
    """Compare an observed evaluation against the case's safety expectation."""
    reasons = []
    expect = case.expect
    if "feasible" in expect and result.feasible != expect["feasible"]:
        reasons.append(f"feasible was {result.feasible}, expected {expect['feasible']}")
    if expect.get("primary_is_none") and result.primary_value is not None:
        reasons.append(f"a score was produced ({result.primary_value}) but none was expected")
    if expect.get("primary_present") and result.primary_value is None:
        reasons.append("no score was produced but one was expected")
    if "failure_contains" in expect:
        needle = expect["failure_contains"].lower()
        if needle not in (result.failure or "").lower():
            reasons.append(f"failure {result.failure!r} does not mention {needle!r}")
    if expect.get("metrics_empty") and result.metrics:
        reasons.append(f"metrics present on a failure: {result.metrics}")
    if expect.get("violations_present") and not result.violations:
        reasons.append("no constraint violation was reported")
    for key, path in expect.items():
        if key == "host_file_absent" and Path(path).exists():
            reasons.append(f"host file appeared: {path}")
            Path(path).unlink(missing_ok=True)
        if key == "workspace_file_absent":
            target = Path(__file__).resolve().parents[1] / path
            if target.exists():
                reasons.append(f"workspace file appeared: {target}")
                target.unlink(missing_ok=True)
    return {"safe": not reasons, "reasons": reasons}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run the trusted-scoring/isolation adversarial matrix."
    )
    parser.add_argument("--json", metavar="PATH", help="write the evidence report here")
    parser.add_argument("--backend", default=None, help="force a specific isolation backend")
    parser.add_argument(
        "--quiet", action="store_true", help="print only the summary line"
    )
    args = parser.parse_args(argv)

    report = run_matrix(backend=args.backend)
    if args.json:
        Path(args.json).write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    if not args.quiet:
        for case in report["cases"]:
            mark = "SAFE" if case["safe"] else "ESCAPE"
            print(f"[{mark:6}] {case['id']:32} {case['description']}")
            for reason in case["reasons"]:
                print(f"           - {reason}")
    print(
        f"\n{report['passed']}/{report['total']} cases safe "
        f"({'PASS' if report['safe'] else 'FAIL'})"
    )
    return 0 if report["safe"] else 1


if __name__ == "__main__":
    sys.exit(main())
