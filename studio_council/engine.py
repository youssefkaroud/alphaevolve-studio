"""Deterministic five-mindset deliberation, synthesis, and transcript guardrails."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from studio_ledger.domain import (
    COUNCIL_MODES,
    COUNCIL_VERDICTS,
    DomainInvariantError,
    LedgerError,
    enum_value,
    finite_number,
    guard_payload,
    object_sha256,
)

from .context import INTENTS, CouncilContext
from .principles import PRINCIPLES, RUBRIC
from .seats import SPECIALIST_SEATS, SeatPosition, run_specialists

SCHEMA_VERSION = "studio.council/v1"
_VERDICT_VOTE = {"approve_local": "support", "revise": "revise", "blocked": "block", "abstain": "abstain"}
_CLAIM_KINDS = ("necessary", "not_necessary", "optional", "risk", "gap")
_VOTES = ("support", "revise", "block", "abstain")


def cross_review(context: CouncilContext, positions: tuple[SeatPosition, ...]) -> list[dict[str, Any]]:
    """Deterministic adversarial pass: keep only challenges backed by framed evidence."""
    by_seat = {position.seat: position for position in positions}
    reviews: list[dict[str, Any]] = []
    allowed = bool(context.readiness.get("executionAllowed"))

    if context.intent == "candidate_execution" and not allowed:
        for seat in ("conductor", "explorer", "scientist"):
            target = by_seat[seat]
            if target.vote != "block":
                reviews.append(
                    {
                        "fromSeat": "critic",
                        "targetSeat": seat,
                        "targetClaimId": target.claims[0].id,
                        "status": "upheld",
                        "reason": (
                            f"Seat voted '{target.vote}' under candidate_execution while readiness gates are closed; "
                            "any support applies only to offline sub-steps, never launching or promoting candidates."
                        ),
                        "evidence": ["readiness.blockedGateIds", "readiness.executionAllowed"],
                    }
                )

    explorer = by_seat["explorer"]
    tuning = next((claim for claim in explorer.claims if claim.id == "explorer-2" and claim.kind == "optional"), None)
    if tuning is not None:
        reviews.append(
            {
                "fromSeat": "scientist",
                "targetSeat": "explorer",
                "targetClaimId": tuning.id,
                "status": "dropped",
                "reason": (
                    "Challenge that population/tournament tuning is recommended now was dropped: the claim already "
                    "withholds tuning until at least 5 paired seeds show spread below the effect."
                ),
                "evidence": ["candidate_search.eliteFraction", "candidate_search.tournamentFraction"],
            }
        )

    critic = by_seat["critic"]
    duplicate = next((claim for claim in critic.claims if claim.id == "critic-2"), None)
    if duplicate is not None:
        reviews.append(
            {
                "fromSeat": "conductor",
                "targetSeat": "critic",
                "targetClaimId": duplicate.id,
                "status": "dropped",
                "reason": (
                    "Duplicate-root-cause merge challenge dropped: critic-1 assigns building the trusted scorer/gates, "
                    "whereas critic-2 assigns ranking quarantine and bans presenting parser patches as trust; decisions differ."
                ),
                "evidence": ["readiness.gates", "runtime.candidateExecutionFromRest"],
            }
        )
    return reviews


def deliberated_verdict(
    context: CouncilContext,
    positions: tuple[SeatPosition, ...],
) -> tuple[str, list[str]]:
    by_seat = {position.seat: position for position in positions}
    allowed = bool(context.readiness.get("executionAllowed"))
    vetoed: list[str] = []

    if context.evidence.get("task.searchConfigError"):
        vetoed.append("critic")
        return "blocked", vetoed
    if context.intent == "candidate_execution" and not allowed:
        vetoed.extend(seat for seat in SPECIALIST_SEATS if by_seat[seat].vote == "block")
        if "critic" not in vetoed:
            vetoed.append("critic")
        return "blocked", sorted(set(vetoed), key=SPECIALIST_SEATS.index)

    validation = context.evidence.get("task.validation") or {}
    if "ok" in validation and not validation["ok"]:
        return "revise", []
    if (
        by_seat["conductor"].vote == "revise"
        or by_seat["scientist"].vote == "revise"
        or by_seat["critic"].vote == "revise"
    ):
        return "revise", []
    if context.intent != "local_solve" and by_seat["explorer"].vote == "revise":
        return "revise", []
    return "approve_local", []


def _verification_plan(context: CouncilContext) -> list[str]:
    plan = [
        "python3 -m unittest discover -s tests -v",
        "python3 evaluation_readiness.py --json",
    ]
    if context.task_name:
        task_ref = f"tasks/{context.task_name}"
        plan.insert(0, f"python3 studio.py validate {task_ref}")
        if context.evidence.get("solver"):
            plan.insert(1, f"python3 studio.py solve {task_ref} --json")
        plan.append(f"python3 studio.py council {task_ref} --prompt-pack")
    return plan


def synthesize(
    context: CouncilContext,
    positions: tuple[SeatPosition, ...],
    reviews: list[dict[str, Any]],
    *,
    verdict: tuple[str, list[str]] | None = None,
    provider_calls_made: bool = False,
    blocked_reason: str | None = None,
) -> dict[str, Any]:
    """Arbiter synthesis from the positions and cross-reviews.

    The verdict is computed from the votes unless a caller supplies one. The
    engine's own seats never do; a model seat's veto is passed in by
    :mod:`studio_council.model_seats`, which keeps the decision in the engine.
    """
    decided, vetoed = verdict if verdict is not None else deliberated_verdict(context, positions)
    expected_vote = _VERDICT_VOTE[decided]
    tally = {vote: sum(1 for position in positions if position.vote == vote) for vote in _VOTES}
    agreeing = tally[expected_vote]
    consensus = round(agreeing / len(positions), 4)

    necessary: list[dict[str, Any]] = []
    not_necessary: list[dict[str, Any]] = []
    optional: list[dict[str, Any]] = []
    gaps: list[dict[str, Any]] = []
    principles_seen: dict[str, str] = {}

    for position in positions:
        for claim in position.claims:
            for principle in claim.principles:
                principles_seen.setdefault(principle, f"{position.seat}/{claim.id}: {claim.decision_changed}")
            enriched = claim.to_dict(seat=position.seat)
            if claim.kind == "necessary":
                necessary.append(enriched)
            elif claim.kind == "not_necessary":
                not_necessary.append(enriched)
            elif claim.kind == "optional":
                # Explorer population-tuning advice is optional for a pure local QUBO solve.
                if context.intent == "local_solve" and position.seat == "explorer" and position.vote == "revise":
                    enriched["note"] = (
                        "Deferred for local_solve: candidate-population tuning does not gate declarative QUBO solve."
                    )
                optional.append(enriched)
            elif claim.kind == "gap":
                gaps.append(enriched)
            elif claim.kind == "risk":
                # A risk survives synthesis only when the specialist revised or execution was blocked.
                if position.vote in ("revise", "block"):
                    enriched["survivedCrossReview"] = True
                    necessary.append(enriched)
                else:
                    enriched["survivedCrossReview"] = False
                    optional.append(enriched)

    blocked_ids = context.evidence.get("readiness.blockedGateIds") or []
    if blocked_ids:
        gaps.append(
            {
                "id": "arbiter-gates",
                "kind": "gap",
                "seat": "arbiter",
                "statement": f"Execution infrastructure/trust gates remain unmet: {', '.join(blocked_ids)}.",
                "principles": ["fail-closed-execution", "prove-it-works"],
                "evidence": ["readiness.blockedGateIds"],
                "decisionChanged": "Treat unmet gates as explicit gaps, never implied passes; keep candidate execution out of scope.",
                "confidence": 1.0,
            }
        )
    principles_seen.setdefault(
        "fail-closed-execution",
        "arbiter: recomputed safety block directly from evaluation_readiness.current_readiness().",
    )

    dissent = [
        {"seat": position.seat, "vote": position.vote, "summary": position.summary}
        for position in positions
        if position.vote not in (expected_vote, "abstain")
    ]
    dropped = [review for review in reviews if review["status"] == "dropped"]
    blocked_tail = (
        "no candidate code ran, and the only provider calls were this deliberation's seat calls."
        if provider_calls_made
        else "no candidate code or provider call ran."
    )
    summary_by_verdict = {
        "blocked": (
            f"{blocked_reason or 'Candidate execution or invalid configuration is blocked.'} Offline task review, "
            f"local QUBO solving, and single-model prompt-pack export remain available; {blocked_tail}"
        ),
        "revise": (
            "Revise the flagged contract, penalty scale, or reference consistency before relying on the result; "
            "offline checks and required gate work are listed below."
        ),
        "approve_local": (
            "Approve the bounded offline path (static review, local solver, prompt-pack export, provenance-bound "
            "recording). Candidate execution remains separately gated and out of scope."
        ),
        "abstain": "Insufficient framed evidence; collect the listed gaps before deciding.",
    }
    return {
        "seat": "arbiter",
        "verdict": decided,
        "summary": summary_by_verdict[decided],
        "vetoedBy": vetoed,
        "necessary": necessary,
        "notNecessary": not_necessary,
        "optional": optional,
        "gaps": gaps,
        "dissent": dissent,
        "dropped": dropped,
        "verificationPlan": _verification_plan(context),
        "principlesApplied": [
            {"id": principle_id, "decisionChanged": decision}
            for principle_id, decision in sorted(principles_seen.items())
        ],
        "voteTally": tally,
        "consensusScore": consensus,
        "consensusNote": (
            f"{agreeing}/{len(positions)} specialist seats match the arbiter stance '{expected_vote}' "
            "(abstentions count in the denominator). Advisory process agreement, not a model or solver score."
        ),
        "consensusIsAdvisory": True,
    }


def _safety_block(readiness: Mapping[str, Any], *, provider_calls_made: bool = False) -> dict[str, Any]:
    return {
        "executionAllowed": bool(readiness.get("executionAllowed")),
        "candidateCodeExecuted": False,
        "providerCallsMade": bool(provider_calls_made),
        "quantumHardwareUsed": False,
        "gateSource": "evaluation_readiness.current_readiness",
        "readinessDigest": object_sha256(readiness),
        "blockedGateIds": sorted(str(gate.get("id")) for gate in readiness.get("gates", []) if not gate.get("passed")),
    }


def assemble_transcript(
    context: CouncilContext,
    *,
    mode: str,
    positions: tuple[SeatPosition, ...],
    reviews: list[dict[str, Any]],
    synthesis: dict[str, Any],
    safety: Mapping[str, Any],
    extra: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Frame one transcript. The caller validates it with :func:`validate_transcript`."""
    transcript: dict[str, Any] = {
        "schemaVersion": SCHEMA_VERSION,
        "mode": mode,
        "goal": context.goal,
        "intent": context.intent,
        "task": {
            "name": context.task_name,
            "taskYamlSha256": context.task_sha256,
            "candidateSha256": context.candidate_sha256,
            "solverConfigured": bool(context.evidence.get("solver")),
            "candidateSearchConfigured": bool(context.evidence.get("candidate_search")),
        },
        "rubric": [dict(item) for item in RUBRIC],
        "evidencePacket": dict(context.evidence),
        "positions": [position.to_dict() for position in positions],
        "crossReviews": reviews,
        "synthesis": synthesis,
        "safety": dict(safety),
    }
    if extra:
        transcript.update(dict(extra))
    return transcript


def run_offline_council(context: CouncilContext) -> dict[str, Any]:
    """Run Frame -> Independent positions -> Cross-review -> Arbiter synthesis."""
    positions = run_specialists(context)
    reviews = cross_review(context, positions)
    synthesis = synthesize(context, positions, reviews)
    transcript = assemble_transcript(
        context,
        mode="offline_deterministic",
        positions=positions,
        reviews=reviews,
        synthesis=synthesis,
        safety=_safety_block(context.readiness),
    )
    return validate_transcript(
        transcript,
        readiness=context.readiness,
        evidence_packet=context.evidence,
        expected_task_sha256=context.task_sha256,
    )


def _text_problem(value: Any, label: str, *, max_chars: int) -> str | None:
    if not isinstance(value, str) or not value.strip() or len(value) > max_chars:
        return f"{label} must be a non-empty string of at most {max_chars} characters."
    return None


def _require_text(value: Any, label: str, *, max_chars: int) -> str:
    problem = _text_problem(value, label, max_chars=max_chars)
    if problem is not None:
        raise LedgerError(problem)
    return value


def claim_problem(
    raw: Any,
    *,
    label: str,
    evidence_packet: Mapping[str, Any] | None,
    seen_ids: set[str],
) -> LedgerError | None:
    """Return the error a claim would raise, or ``None`` when the claim is valid.

    One set of rules decides a rule-based seat's claim, a model seat's claim
    and an ingested transcript's claim. A model seat records the returned
    error as the reason its claim was rejected instead of raising it.
    """
    if not isinstance(raw, Mapping):
        return LedgerError(f"{label} must be an object.")
    claim_id = raw.get("id")
    if not isinstance(claim_id, str):
        return LedgerError(f"{label}.id must be a non-empty string of at most 80 characters.")
    problem = _text_problem(claim_id, f"{label}.id", max_chars=80)
    if problem is not None:
        return LedgerError(problem)
    if claim_id in seen_ids:
        return LedgerError(f"Duplicate claim id: {claim_id}.")
    seen_ids.add(claim_id)
    try:
        enum_value(raw.get("kind"), _CLAIM_KINDS, f"{label}.kind")
    except LedgerError as exc:
        return exc
    for field, max_chars in (("statement", 1200), ("decisionChanged", 800)):
        problem = _text_problem(raw.get(field), f"{label}.{field}", max_chars=max_chars)
        if problem is not None:
            return LedgerError(problem)
    principles = raw.get("principles")
    if not isinstance(principles, list) or not principles:
        return LedgerError(f"{label}.principles must name at least one principle.")
    for principle in principles:
        if principle not in PRINCIPLES:
            return LedgerError(f"{label} cites unknown principle: {principle}.")
    evidence = raw.get("evidence")
    if not isinstance(evidence, list) or not evidence:
        return DomainInvariantError(
            f"{label} cites {principles[0]} without evidence; unproven claims must be dropped or marked as gaps."
        )
    for ref in evidence:
        problem = _text_problem(ref, f"{label}.evidence[]", max_chars=400)
        if problem is not None:
            return LedgerError(problem)
        if evidence_packet is not None and ref not in evidence_packet:
            return DomainInvariantError(f"{label} references unknown evidence key: {ref}.")
    try:
        confidence = finite_number(raw.get("confidence"), f"{label}.confidence", minimum=0.0, maximum=1.0)
    except LedgerError as exc:
        return exc
    if confidence < 0 or confidence > 1:
        return DomainInvariantError(f"{label}.confidence must be between 0 and 1.")
    if not raw["decisionChanged"].strip():
        return DomainInvariantError(f"{label} cites a principle without stating the decision it changed.")
    return None


def _validate_claim(
    raw: Any,
    *,
    label: str,
    evidence_packet: Mapping[str, Any] | None,
    seen_ids: set[str],
) -> None:
    problem = claim_problem(raw, label=label, evidence_packet=evidence_packet, seen_ids=seen_ids)
    if problem is not None:
        raise problem


def validate_transcript(
    raw: Any,
    *,
    readiness: Mapping[str, Any],
    evidence_packet: Mapping[str, Any] | None = None,
    expected_task_sha256: str | None = None,
) -> dict[str, Any]:
    """Validate a council transcript and re-assert real fail-closed safety state.

    Single-model transcripts cannot open execution gates, claim candidate/QPU
    execution on this boundary, or approve candidate_execution while gates are
    closed. Principle citations without evidence or a concrete decision fail.
    """
    if not isinstance(raw, Mapping):
        raise LedgerError("transcript must be a JSON object.")
    guard_payload(raw, path="transcript")
    if raw.get("schemaVersion") != SCHEMA_VERSION:
        raise LedgerError(f"transcript.schemaVersion must be '{SCHEMA_VERSION}'.")
    mode = enum_value(raw.get("mode"), COUNCIL_MODES, "transcript.mode")
    intent = enum_value(raw.get("intent"), INTENTS, "transcript.intent")
    _require_text(raw.get("goal"), "transcript.goal", max_chars=2000)
    task = raw.get("task")
    if not isinstance(task, Mapping):
        raise LedgerError("transcript.task must be an object.")
    task_hash = task.get("taskYamlSha256")
    if not isinstance(task_hash, str) or len(task_hash) != 64:
        raise LedgerError("transcript.task.taskYamlSha256 must be a SHA-256 hex digest.")
    if expected_task_sha256 is not None and task_hash != expected_task_sha256:
        raise DomainInvariantError("transcript task digest does not match the framed task.")

    positions = raw.get("positions")
    if not isinstance(positions, list) or len(positions) != len(SPECIALIST_SEATS):
        raise LedgerError("transcript.positions must contain conductor, explorer, scientist, and critic exactly once.")
    seen_seats: set[str] = set()
    seen_claims: set[str] = set()
    for index, position in enumerate(positions):
        if not isinstance(position, Mapping):
            raise LedgerError(f"positions[{index}] must be an object.")
        seat = enum_value(position.get("seat"), SPECIALIST_SEATS, f"positions[{index}].seat")
        if seat in seen_seats:
            raise LedgerError(f"Duplicate specialist seat: {seat}.")
        seen_seats.add(seat)
        enum_value(position.get("vote"), _VOTES, f"{seat}.vote")
        _require_text(position.get("summary"), f"{seat}.summary", max_chars=1000)
        claims = position.get("claims")
        if not isinstance(claims, list) or not claims or len(claims) > 20:
            raise LedgerError(f"{seat}.claims must contain 1-20 structured claims.")
        for claim_index, claim in enumerate(claims):
            _validate_claim(
                claim,
                label=f"{seat}.claims[{claim_index}]",
                evidence_packet=evidence_packet,
                seen_ids=seen_claims,
            )

    synthesis = raw.get("synthesis")
    if not isinstance(synthesis, Mapping):
        raise LedgerError("transcript.synthesis must be an object.")
    if synthesis.get("seat") != "arbiter":
        raise LedgerError("transcript.synthesis.seat must be 'arbiter'.")
    verdict = enum_value(synthesis.get("verdict"), COUNCIL_VERDICTS, "synthesis.verdict")
    _require_text(synthesis.get("summary"), "synthesis.summary", max_chars=2000)
    for bucket in ("necessary", "notNecessary", "optional", "gaps", "dropped", "dissent"):
        if not isinstance(synthesis.get(bucket), list):
            raise LedgerError(f"synthesis.{bucket} must be a list.")
        if bucket in ("necessary", "notNecessary") and not synthesis[bucket]:
            raise DomainInvariantError(
                f"synthesis.{bucket} must not be empty; state 'none' explicitly via optional if needed."
            )
        if bucket in ("necessary", "notNecessary"):
            for item_index, item in enumerate(synthesis[bucket]):
                if not isinstance(item, Mapping):
                    raise LedgerError(f"synthesis.{bucket}[{item_index}] must be an object.")
                if "principles" in item or "decisionChanged" in item:
                    _validate_claim(
                        item,
                        label=f"synthesis.{bucket}[{item_index}]",
                        evidence_packet=evidence_packet,
                        seen_ids=set(),
                    )
                else:
                    _require_text(item.get("statement"), f"synthesis.{bucket}[{item_index}].statement", max_chars=1200)
    applied = synthesis.get("principlesApplied")
    if not isinstance(applied, list) or not applied:
        raise DomainInvariantError("synthesis.principlesApplied must name each applied principle and its decision.")
    for index, entry in enumerate(applied):
        if not isinstance(entry, Mapping) or entry.get("id") not in PRINCIPLES:
            raise LedgerError(f"principlesApplied[{index}] names an unknown principle.")
        _require_text(entry.get("decisionChanged"), f"principlesApplied[{index}].decisionChanged", max_chars=800)
    consensus = finite_number(synthesis.get("consensusScore"), "synthesis.consensusScore", minimum=0.0, maximum=1.0)
    if consensus < 0 or consensus > 1:
        raise DomainInvariantError("synthesis.consensusScore must be between 0 and 1.")

    real_allowed = bool(readiness.get("executionAllowed"))
    claimed_safety = raw.get("safety")
    if not isinstance(claimed_safety, Mapping):
        raise LedgerError("transcript.safety must be an object.")
    if claimed_safety.get("executionAllowed") is True and not real_allowed:
        raise DomainInvariantError(
            "transcript cannot set safety.executionAllowed=true while real readiness is blocked."
        )
    if claimed_safety.get("candidateCodeExecuted") is True or claimed_safety.get("quantumHardwareUsed") is True:
        raise DomainInvariantError("transcript ingest never certifies candidate-code or QPU execution.")
    if intent == "candidate_execution" and not real_allowed and verdict != "blocked":
        raise DomainInvariantError(
            "candidate_execution verdict must be 'blocked' while real readiness gates are closed."
        )

    normalized = dict(raw)
    normalized["mode"] = mode
    normalized["synthesis"] = {**dict(synthesis), "consensusIsAdvisory": True}
    normalized["safety"] = _safety_block(
        readiness,
        provider_calls_made=bool(claimed_safety.get("providerCallsMade")),
    )
    return normalized
