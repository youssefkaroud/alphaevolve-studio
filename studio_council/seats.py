"""Independent specialist mindsets for Studio's five-seat council."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from .context import CouncilContext

Vote = Literal["support", "revise", "block", "abstain"]
ClaimKind = Literal["necessary", "not_necessary", "optional", "risk", "gap"]
SPECIALIST_SEATS = ("conductor", "explorer", "scientist", "critic")


@dataclass(frozen=True)
class Claim:
    id: str
    kind: ClaimKind
    statement: str
    principles: tuple[str, ...]
    evidence: tuple[str, ...]
    decision_changed: str
    confidence: float

    def to_dict(self, *, seat: str | None = None) -> dict[str, Any]:
        body: dict[str, Any] = {
            "id": self.id,
            "kind": self.kind,
            "statement": self.statement,
            "principles": list(self.principles),
            "evidence": list(self.evidence),
            "decisionChanged": self.decision_changed,
            "confidence": self.confidence,
        }
        if seat is not None:
            body["seat"] = seat
        return body


@dataclass(frozen=True)
class SeatPosition:
    seat: str
    vote: Vote
    summary: str
    claims: tuple[Claim, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "seat": self.seat,
            "vote": self.vote,
            "summary": self.summary,
            "claims": [claim.to_dict() for claim in self.claims],
        }


def conductor_position(context: CouncilContext) -> SeatPosition:
    claims: list[Claim] = []
    vote: Vote = "support"
    state_evidence = "architecture.stateOwners" if "architecture.stateOwners" in context.evidence else "task.modules"
    claims.append(
        Claim(
            "conductor-1",
            "necessary",
            "Keep one authoritative owner per decision: evaluation_readiness.py owns execution gates, task.yaml owns "
            "declarative search, and one shared domain vocabulary backs CLI, stdlib REST, OpenAPI, and the optional sidecar.",
            ("model-the-domain", "laziness-protocol"),
            (state_evidence, "readiness.executionAllowed", "runtime.pythonStdlibWorkbench"),
            "Adapters call shared Python domain normalizers instead of re-implementing gate or trust rules per transport.",
            0.95,
        )
    )
    claims.append(
        Claim(
            "conductor-2",
            "not_necessary",
            "Do not make Spring Boot, an external database server, npm install, or a CDN mandatory for loopback Studio startup.",
            ("laziness-protocol", "subtract-before-you-add"),
            ("runtime.pythonStdlibWorkbench", "runtime.candidateExecutionFromRest"),
            "Keep run_local_studio.sh on JDK + Python stdlib with SQLite WAL; ship Spring Boot as an opt-in sidecar.",
            0.92,
        )
    )
    if context.intent == "candidate_execution":
        vote = "block"
        claims.append(
            Claim(
                "conductor-3",
                "not_necessary",
                "Do not add a browser/REST candidate-evolution launcher or weaken gates to make the council appear autonomous.",
                ("fail-closed-execution", "laziness-protocol"),
                ("runtime.candidateExecutionFromRest", "readiness.blockedGateIds"),
                "Route requested evolution to offline task/solver review plus the terminal wrapper only after gates pass.",
                0.97,
            )
        )
    validation = context.evidence.get("task.validation")
    if isinstance(validation, dict) and not validation.get("ok"):
        vote = "revise" if vote != "block" else vote
        claims.append(
            Claim(
                "conductor-4",
                "necessary",
                "Resolve static task validation errors before running solvers or exporting model prompt packs for this task.",
                ("boundary-discipline", "prove-it-works"),
                ("task.validation",),
                "Block progression on invalid task contract/configuration rather than deliberating over malformed input.",
                0.96,
            )
        )
    if context.evidence.get("candidate_search") and context.evidence.get("solver"):
        claims.append(
            Claim(
                "conductor-5",
                "necessary",
                "Keep candidate-population selection (temporary upstream adapter) distinct from declarative QUBO solving "
                "(studio.py solve), even when one task configures both.",
                ("model-the-domain", "boundary-discipline"),
                ("candidate_search", "solver", "task.validation"),
                "Report and record QUBO solver outcomes without implying the task's program.py or LLM loop ran.",
                0.94,
            )
        )
    summary = (
        "Frame accepted with five rubric criteria; keep default startup minimal and single-owner boundaries explicit."
        if vote == "support"
        else f"Conductor votes {vote}: scope or validation preconditions must be resolved first."
    )
    return SeatPosition("conductor", vote, summary, tuple(claims))


def explorer_position(context: CouncilContext) -> SeatPosition:
    search = context.evidence.get("candidate_search")
    if context.intent == "candidate_execution" and not context.readiness.get("executionAllowed"):
        return SeatPosition(
            "explorer",
            "block",
            "Genetic candidate selection is ready for dry-run wiring only; live candidate loops remain readiness-gated.",
            (
                Claim(
                    "explorer-1",
                    "gap",
                    "No live pinned-upstream + trusted-scorer run has demonstrated candidate-loop improvement on this task.",
                    ("prove-it-works", "fail-closed-execution"),
                    ("readiness.blockedGateIds", "candidate_search"),
                    "Limit exploration to dry-run checks and offline population tests until execution gates pass.",
                    0.95,
                ),
            ),
        )
    if not search:
        return SeatPosition(
            "explorer",
            "abstain",
            "No genetic candidate population is configured; selection-pressure advice is not applicable.",
            (
                Claim(
                    "explorer-1",
                    "not_necessary",
                    "Do not enable genetic candidate selection by default without observed stagnation or selection-pressure evidence.",
                    ("subtract-before-you-add", "explain-the-number"),
                    ("candidate_search",),
                    "Leave upstream population behavior unchanged for tasks that have not shown a selection bottleneck.",
                    0.85,
                ),
            ),
        )
    claims: list[Claim] = []
    vote: Vote = "support"
    claims.append(
        Claim(
            "explorer-1",
            "necessary",
            f"Bind population={search['populationSize']}, tournament={search['tournamentSize']}, "
            f"elites={search['eliteCount']}, and seed={search['seed']} into run provenance; LLM diff remains the proposer.",
            ("model-the-domain", "explain-the-number"),
            ("candidate_search",),
            "Record genetic parameters with dry-run/run metadata and describe the adapter as tournament/elitist selection only.",
            0.93,
        )
    )
    elite_fraction = float(context.evidence["candidate_search.eliteFraction"])
    tournament_fraction = float(context.evidence["candidate_search.tournamentFraction"])
    if elite_fraction > 0.25:
        vote = "revise"
        claims.append(
            Claim(
                "explorer-2",
                "risk",
                f"Elite fraction {elite_fraction:.1%} exceeds 25% of the population, which can collapse diversity.",
                ("explain-the-number", "fix-root-causes"),
                ("candidate_search.eliteFraction", "candidate_search"),
                "Require a paired-seed diversity/stagnation comparison before keeping a high elite quota.",
                0.82,
            )
        )
    else:
        claims.append(
            Claim(
                "explorer-2",
                "optional",
                f"Elite fraction {elite_fraction:.1%} and tournament fraction "
                f"{tournament_fraction:.1%} are moderate on paper; compare at least 5 paired seeds before tuning them.",
                ("explain-the-number", "prove-it-works"),
                ("candidate_search.eliteFraction", "candidate_search.tournamentFraction"),
                "Keep configured defaults until paired-seed runs show a spread smaller than the tuning effect; no unmeasured tweak.",
                0.8,
            )
        )
    if tournament_fraction > 0.2 or search["tournamentSize"] >= 8:
        vote = "revise"
        claims.append(
            Claim(
                "explorer-3",
                "risk",
                f"Tournament size {search['tournamentSize']} creates strong selection pressure and risks premature convergence.",
                ("model-the-domain", "explain-the-number"),
                ("candidate_search.tournamentFraction", "candidate_search"),
                "Test smaller tournaments against the current setting on identical seeds before adopting larger tournaments.",
                0.84,
            )
        )
    claims.append(
        Claim(
            "explorer-4",
            "not_necessary",
            "Do not add AST-level source crossover/mutation or claim it exists before proving selection is the limiting factor.",
            ("laziness-protocol", "prove-it-works"),
            ("candidate_search",),
            "Reject scope expansion into source-tree operators without a measured stagnation root cause.",
            0.9,
        )
    )
    return SeatPosition(
        "explorer",
        vote,
        "Selection settings are bounded and reproducible; tuning claims stay withheld pending paired-seed evidence."
        if vote == "support"
        else "Selection pressure or elitism warrants a paired-seed check before adoption.",
        tuple(claims),
    )


def scientist_position(context: CouncilContext) -> SeatPosition:
    solver = context.evidence.get("solver")
    qubo = context.evidence.get("qubo")
    summary = context.evidence.get("solver_summary")
    if not solver or not qubo:
        return SeatPosition(
            "scientist",
            "abstain",
            "No declarative QUBO solver is configured on this context.",
            (
                Claim(
                    "scientist-1",
                    "not_necessary",
                    "Do not force QUBO/QAOA configuration onto tasks that are not small discrete binary-quadratic problems.",
                    ("subtract-before-you-add", "classical-simulation-honesty"),
                    ("solver", "qubo"),
                    "Reserve QAOA/hybrid solver work for validated QUBO tasks within declared classical-simulation bounds.",
                    0.9,
                ),
            ),
        )
    claims: list[Claim] = []
    vote: Vote = "support"
    claims.append(
        Claim(
            "scientist-1",
            "necessary",
            f"Keep {solver['method']} labeled as local classical CPU computation: QAOA is p=1 with at most "
            f"{solver['qaoaMaxVariables']} variables (task has {qubo['variableCount']}), with no QPU or quantum-advantage claim.",
            ("classical-simulation-honesty", "explain-the-number"),
            ("solver", "qubo"),
            "Persist backend=local classical CPU and quantumHardwareUsed=false on every recorded solver score.",
            0.98,
        )
    )
    if qubo["penaltyMayBeBelowReward"]:
        vote = "revise"
        claims.append(
            Claim(
                "scientist-2",
                "risk",
                f"Weakest negative coupling ({qubo['minNegativeCouplingMagnitude']:g}) does not exceed max positive linear "
                f"reward ({qubo['maxPositiveLinear']:g}); verify whether penalties always dominate constraint violations.",
                ("fix-root-causes", "prove-it-works"),
                ("qubo", "solver_summary"),
                "Check penalty dominance against the exact classical reference before treating high objectives as feasible.",
                0.85,
            )
        )
    if solver["exactReferenceAvailable"]:
        claims.append(
            Claim(
                "scientist-3",
                "necessary",
                "Record the exact classical reference and signed optimality gap alongside any heuristic or sampled objective.",
                ("explain-the-number", "trusted-score-provenance"),
                ("solver", "qubo"),
                "Write exact-classical baseline and solver rows under separate trust tiers in the same task/metric namespace.",
                0.95,
            )
        )
    else:
        claims.append(
            Claim(
                "scientist-3",
                "gap",
                f"Instance has {qubo['variableCount']} variables (>{solver['exactReferenceMaxVariables']}), so no exhaustive "
                "reference is attached; a quality gap cannot be claimed from exact enumeration.",
                ("explain-the-number",),
                ("solver", "qubo"),
                "Add a reduced exact sub-instance or classical lower/upper bound before reporting solution quality.",
                0.9,
            )
        )
    if summary:
        expected = summary.get("qaoaExpectedObjective")
        objective = summary.get("objective")
        exact = summary.get("exactObjective")
        if expected is not None and objective is not None and objective > expected + 1e-9:
            claims.append(
                Claim(
                    "scientist-4",
                    "necessary",
                    f"Best sampled objective ({objective:g}) exceeds analytic angle expectation ({expected:g}); "
                    f"report best-of-shots, expectation, and sampled mean ({summary.get('qaoaSampledMean')}) separately.",
                    ("explain-the-number", "encode-lessons-in-structure"),
                    ("solver_summary",),
                    "Store qaoa_expected_objective as its own metric so best-of-shots is never read as expected performance.",
                    0.97,
                )
            )
        if exact is not None and objective is not None and objective > exact + 1e-9:
            vote = "revise"
            claims.append(
                Claim(
                    "scientist-5",
                    "risk",
                    f"Reported objective ({objective:g}) exceeds the exact maximization reference ({exact:g}), indicating "
                    "a direction, penalty, or reference mismatch.",
                    ("fix-root-causes", "trusted-score-provenance"),
                    ("solver_summary",),
                    "Hold quality claims and audit objective sign/reference computation before ranking the result.",
                    0.95,
                )
            )
        claims.append(
            Claim(
                "scientist-6",
                "gap",
                "Attached solve is one deterministic seed/angle-grid run, not a multi-seed distribution or hardware benchmark.",
                ("explain-the-number", "prove-it-works"),
                ("solver_summary",),
                "Label evidence as single-run fixture verification; do not generalize speedup or success probability from it.",
                0.94,
            )
        )
    else:
        claims.append(
            Claim(
                "scientist-4",
                "gap",
                "No fresh solver output was attached to this deliberation, so numerical quality is unmeasured here.",
                ("prove-it-works", "explain-the-number"),
                ("solver_summary", "solver"),
                "Run studio.py solve TASK --json before quoting objective or gap numbers for this task.",
                0.93,
            )
        )
    claims.append(
        Claim(
            "scientist-7",
            "not_necessary",
            "Do not add QPU adapters, p>1 circuit search, or quantum-advantage claims before p=1 limits and instance scale justify them.",
            ("subtract-before-you-add", "classical-simulation-honesty"),
            ("solver", "qubo"),
            "Keep quantum work scoped to the bounded local p=1 classical statevector path.",
            0.95,
        )
    )
    return SeatPosition(
        "scientist",
        vote,
        "Classical-simulation bounds and exact-comparison rules hold; distinguish best-of-shots from expectation."
        if vote == "support"
        else "Penalty scale or reference consistency needs revision before quality claims.",
        tuple(claims),
    )


def critic_position(context: CouncilContext) -> SeatPosition:
    allowed = bool(context.readiness.get("executionAllowed"))
    blocked_ids = context.evidence.get("readiness.blockedGateIds") or []
    validation = context.evidence.get("task.validation") or {}
    invalid_task = bool(context.evidence.get("task.searchConfigError")) or ("ok" in validation and not validation["ok"])
    claims: list[Claim] = []
    vote: Vote = "support"
    if context.intent == "candidate_execution":
        vote = "revise" if allowed else "block"
    elif invalid_task:
        vote = "revise" if not context.evidence.get("task.searchConfigError") else "block"
    evaluator = (context.evidence.get("task.modules") or {}).get("evaluator", "generic candidate evaluator")
    claims.append(
        Claim(
            "critic-1",
            "necessary",
            "Replace candidate-reported score trust with an independent controller-side scorer and pass adversarial "
            f"container tests before enabling candidate execution (blocked gates: {', '.join(blocked_ids) or 'none'}).",
            ("fix-root-causes", "fail-closed-execution", "trusted-score-provenance"),
            ("readiness.gates", "readiness.blockedGateIds"),
            "Keep candidate execution blocked; require scorerSha256 for any future trusted_rescore record.",
            0.99,
        )
    )
    claims.append(
        Claim(
            "critic-2",
            "not_necessary",
            f"Do not treat delimiter/random-token parser patches on {evaluator} as root-cause score integrity, and never "
            "rank untrusted_candidate_claim or advisory_council records with verified results.",
            ("fix-root-causes", "trusted-score-provenance", "model-the-domain"),
            ("readiness.gates", "task.modules")
            if "task.modules" in context.evidence
            else ("readiness.gates", "runtime.candidateExecutionFromRest"),
            "Quarantine untrusted/advisory records outside rankings; keep parser patch labeled defense-in-depth only.",
            0.98,
        )
    )
    claims.append(
        Claim(
            "critic-3",
            "necessary",
            "Reject credential fields and secret-like strings recursively at every REST/CLI ingest boundary; keep paid "
            "model calls terminal-only with hidden key entry and explicit per-run consent.",
            ("boundary-discipline", "fail-closed-execution"),
            ("runtime.candidateExecutionFromRest", "readiness.gates"),
            "Return 400 without echoing offending values; prompt packs contain no key fields or provider endpoints.",
            0.97,
        )
    )
    summary = (
        "Candidate execution requested while gates are closed: adversary vetoes execution and score promotion."
        if vote == "block"
        else "Offline deliberation/solve is acceptable; execution, credential, and trust-tier boundaries remain enforced."
    )
    return SeatPosition("critic", vote, summary, tuple(claims))


def run_specialists(context: CouncilContext) -> tuple[SeatPosition, ...]:
    """Each seat reads only the shared framed context, never another seat's prose."""
    return (
        conductor_position(context),
        explorer_position(context),
        scientist_position(context),
        critic_position(context),
    )
