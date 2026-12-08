"""Named decision principles used by Studio's five council seats.

The pstack-derived entries are concise Studio adaptations of workflow principles
from backnotprop/pstack (Copyright (c) 2026 Lauren Tan, MIT; see
THIRD_PARTY_NOTICES.md). A citation is only valid when a claim also supplies
resolvable evidence and states the decision it changed.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Principle:
    id: str
    rule: str
    origin: str


PRINCIPLES: dict[str, Principle] = {
    item.id: item
    for item in (
        Principle(
            "laziness-protocol",
            "Prefer the smallest change that satisfies the contract; keep one decision in one place instead of duplicating adapters.",
            "pstack-adapted",
        ),
        Principle(
            "subtract-before-you-add",
            "Remove dead paths, duplicate validators, and speculative layers before adding new machinery.",
            "pstack-adapted",
        ),
        Principle(
            "model-the-domain",
            "Encode trust tiers, gates, run states, and seat rules as explicit domain types and constraints rather than scattered flags.",
            "pstack-adapted",
        ),
        Principle(
            "boundary-discipline",
            "Validate and narrow untrusted input once at CLI/REST/config boundaries; keep deliberation and scoring logic pure inside.",
            "pstack-adapted",
        ),
        Principle(
            "fix-root-causes",
            "Trace score forgery or run failures to the trust/execution boundary that caused them; do not treat delimiter patches as trust.",
            "pstack-adapted",
        ),
        Principle(
            "prove-it-works",
            "Accept only checks run against the real artifact or live local service; compilation or self-report alone is not proof.",
            "pstack-adapted",
        ),
        Principle(
            "explain-the-number",
            "Bind every reported score or latency to run count, spread or single-run status, limiter, and what else it could be measuring.",
            "pstack-adapted",
        ),
        Principle(
            "make-operations-idempotent",
            "Converge retries on the same recorded state via idempotency keys and content digests; conflicting reuse fails closed.",
            "pstack-adapted",
        ),
        Principle(
            "separate-before-serializing-shared-state",
            "Give independent runs their own keys and isolate storage writes structurally (WAL transactions) instead of shared mutable process state.",
            "pstack-adapted",
        ),
        Principle(
            "test-behavior-not-implementation",
            "Assert observable HTTP/persisted behavior and failure cases that survive internal refactors.",
            "pstack-adapted",
        ),
        Principle(
            "encode-lessons-in-structure",
            "Turn repeated review rules into schema, parity, or contract checks rather than prose reminders.",
            "pstack-adapted",
        ),
        Principle(
            "build-the-lever",
            "Ship a rerunnable command or contract test that proves the behavior instead of one-off manual inspection.",
            "pstack-adapted",
        ),
        Principle(
            "trusted-score-provenance",
            "Bind every score to its trust tier and config/candidate/scorer hashes; never rank untrusted candidate claims with verified results.",
            "studio",
        ),
        Principle(
            "fail-closed-execution",
            "Candidate execution stays blocked until trusted scoring and adversarial isolation pass; missing evidence is a gap, never a pass.",
            "studio",
        ),
        Principle(
            "classical-simulation-honesty",
            "Label QAOA as local classical p=1 CPU statevector simulation within declared bounds, with no QPU or quantum-advantage claim.",
            "studio",
        ),
    )
}

RUBRIC: tuple[dict[str, str], ...] = (
    {
        "id": "score_integrity",
        "criterion": "Scores carry trust tier and provenance; untrusted claims cannot enter verified rankings.",
        "donePredicate": "Domain checks reject missing provenance and rankings partition by task, metric, and trust tier.",
    },
    {
        "id": "execution_safety",
        "criterion": "Candidate execution and paid provider calls remain behind existing fail-closed gates.",
        "donePredicate": "evaluation_readiness reports executionAllowed=false unless all gates pass; REST accepts no credentials.",
    },
    {
        "id": "measurement_validity",
        "criterion": "Best-of-shots, expected values, exact baselines, run count, and limiters are distinguished.",
        "donePredicate": "QAOA best objective and analytic expectation are separate metrics; single runs are labeled as such.",
    },
    {
        "id": "operational_simplicity",
        "criterion": "Default local startup stays JDK + Python stdlib; heavier services remain optional sidecars.",
        "donePredicate": "run_local_studio.sh needs no Maven, npm install, CDN, API key, or external database server.",
    },
    {
        "id": "reproducibility",
        "criterion": "A reviewer can rerun the same checks and get the same structured evidence.",
        "donePredicate": "Seeds, config digests, and rerunnable CLI/contract tests accompany decisions.",
    },
)
