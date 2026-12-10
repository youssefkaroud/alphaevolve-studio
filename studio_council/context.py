"""Read-only evidence framing for council deliberation.

Builds a bounded, canonical evidence packet from static task validation,
declarative ``task.yaml`` configuration, file digests, readiness gates, and an
optional already-computed local solver summary. Candidate code is never imported
or executed.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import evaluation_readiness
from studio_ledger.domain import LedgerError, object_sha256
from studio_search.config import parse_studio_search

INTENTS = (
    "task_review",
    "local_solve",
    "candidate_execution",
    "architecture_review",
    "prompt_pack",
)


@dataclass(frozen=True)
class CouncilContext:
    goal: str
    intent: str
    task_name: str | None
    task_sha256: str
    candidate_sha256: str | None
    readiness: Mapping[str, Any]
    evidence: Mapping[str, Any]
    config: Mapping[str, Any] | None = None


def _file_sha256(path: Path) -> str | None:
    if not path.is_file() or path.is_symlink():
        return None
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _readiness_facts(readiness: Mapping[str, Any]) -> dict[str, Any]:
    gates = {}
    for gate in readiness.get("gates", []):
        gates[str(gate.get("id"))] = {
            "passed": bool(gate.get("passed")),
            "status": str(gate.get("status")),
            "label": str(gate.get("label")),
        }
    return {
        "readiness.executionAllowed": bool(readiness.get("executionAllowed")),
        "readiness.gates": gates,
        "readiness.blockedGateIds": sorted(gate_id for gate_id, gate in gates.items() if not gate["passed"]),
        "readiness.digest": object_sha256(readiness),
    }


def build_task_context(
    task_dir: Path,
    *,
    question: str | None = None,
    intent: str = "task_review",
    solver_summary: Mapping[str, Any] | None = None,
    repo: str | Path | None = None,
) -> CouncilContext:
    """Frame a task read-only; ``studio`` helpers are imported lazily to avoid cycles."""
    if intent not in INTENTS:
        raise LedgerError(f"intent must be one of: {', '.join(INTENTS)}.")
    if question is not None:
        if not isinstance(question, str) or len(question) > 2000:
            raise LedgerError("question must be a string of at most 2000 characters.")
    import studio

    task = task_dir.expanduser().resolve()
    config_path = task / "task.yaml"
    if not task.is_dir() or not config_path.is_file():
        raise LedgerError("Council needs an existing task directory containing task.yaml.")
    config = studio._load_yaml(config_path)
    task_name = str(config.get("name") or task.name)
    validation = studio.validate_task_directory(task)
    search_error: str | None = None
    search = None
    try:
        search = parse_studio_search(config)
    except ValueError as exc:
        search_error = str(exc)

    readiness = evaluation_readiness.current_readiness(repo)
    problem_spec = config.get("problem_spec") or {}
    program_rel = str(problem_spec.get("program_path") or "program.py")
    candidate_path = (task / program_rel).resolve() if not Path(program_rel).is_absolute() else Path(program_rel)
    candidate_hash = _file_sha256(candidate_path) if candidate_path.is_relative_to(task) else None
    task_hash = _file_sha256(config_path) or object_sha256(config)

    evidence: dict[str, Any] = {
        "task.name": task_name,
        "task.yamlSha256": task_hash,
        "task.candidateSha256": candidate_hash,
        "task.mainMetric": problem_spec.get("main_metric_name"),
        "task.llmCallBudget": (config.get("budget") or {}).get("num_llm_calls"),
        "task.modules": config.get("modules") or {},
        "task.validation": {
            "ok": validation.ok,
            "errors": list(validation.errors),
            "warnings": list(validation.warnings),
            "candidateExecuted": False,
        },
        "task.searchConfigError": search_error,
        "council.question": question,
        "council.intent": intent,
        "runtime.pythonStdlibWorkbench": True,
        "runtime.candidateExecutionFromRest": False,
    }
    evidence.update(_readiness_facts(readiness))

    if search is not None and search.candidate_search is not None:
        candidate = search.candidate_search
        evidence["candidate_search"] = {
            "method": candidate.method,
            "populationSize": candidate.population_size,
            "tournamentSize": candidate.tournament_size,
            "eliteCount": candidate.elite_count,
            "seed": candidate.seed,
            "offspringProposer": "upstream-llm-diff",
            "astCrossoverImplemented": False,
        }
        evidence["candidate_search.eliteFraction"] = candidate.elite_count / candidate.population_size
        evidence["candidate_search.tournamentFraction"] = candidate.tournament_size / candidate.population_size
    else:
        evidence["candidate_search"] = None

    if search is not None and search.solver is not None:
        solver = search.solver
        problem = solver.problem
        linear = list(problem.linear)
        negative_couplings = [weight for _, _, weight in problem.quadratic if weight < 0]
        max_reward = max((value for value in linear if value > 0), default=0.0)
        weakest_penalty = min((abs(weight) for weight in negative_couplings), default=None)
        evidence["qubo"] = {
            "name": problem.name,
            "variableCount": len(problem.variables),
            "quadraticTerms": len(problem.quadratic),
            "maxPositiveLinear": max_reward,
            "minNegativeCouplingMagnitude": weakest_penalty,
            "penaltyMayBeBelowReward": (
                weakest_penalty is not None and max_reward > 0 and weakest_penalty <= max_reward
            ),
        }
        evidence["solver"] = {
            "method": solver.method,
            "seed": solver.seed,
            "shots": solver.shots,
            "gridSize": solver.grid_size,
            "populationSize": solver.population_size,
            "generations": solver.generations,
            "qaoaMaxVariables": 12,
            "exactReferenceMaxVariables": 16,
            "exactReferenceAvailable": len(problem.variables) <= 16,
            "backend": "local-classical-cpu",
        }
        evidence["solver.configSha256"] = object_sha256(
            {"task": task_name, "studio_search": config.get("studio_search")}
        )
    else:
        evidence["qubo"] = None
        evidence["solver"] = None

    if solver_summary is not None:
        sample_counts = solver_summary.get("sample_counts") or {}
        evidence["solver_summary"] = {
            "method": solver_summary.get("method"),
            "objective": solver_summary.get("objective"),
            "exactObjective": solver_summary.get("exact_objective"),
            "qaoaExpectedObjective": solver_summary.get("qaoa_expected_objective"),
            "qaoaSampledMean": solver_summary.get("qaoa_sampled_mean"),
            "evaluations": solver_summary.get("evaluations"),
            "shots": sum(sample_counts.values()) if isinstance(sample_counts, Mapping) else 0,
            "runCount": 1,
        }
    else:
        evidence["solver_summary"] = None

    goal = question or (
        f"Review task '{task_name}' for intent '{intent}': state what is necessary, what is not necessary, "
        "what evidence is missing, and the smallest safe next step."
    )
    return CouncilContext(
        goal=goal,
        intent=intent,
        task_name=task_name,
        task_sha256=task_hash,
        candidate_sha256=candidate_hash,
        readiness=readiness,
        evidence=evidence,
        config=config,
    )


def build_architecture_context(
    *,
    goal: str,
    question: str | None = None,
    readiness: Mapping[str, Any] | None = None,
    facts: Mapping[str, Any] | None = None,
) -> CouncilContext:
    if not isinstance(goal, str) or not goal.strip() or len(goal) > 2000:
        raise LedgerError("goal must be a non-empty string of at most 2000 characters.")
    gates = readiness if readiness is not None else evaluation_readiness.current_readiness()
    evidence: dict[str, Any] = {
        "council.question": question,
        "council.intent": "architecture_review",
        "candidate_search": None,
        "solver": None,
        "qubo": None,
        "solver_summary": None,
        "runtime.pythonStdlibWorkbench": True,
        "runtime.candidateExecutionFromRest": False,
        "architecture.defaultStack": "JDK 11 jdk.httpserver + Python 3.11+ stdlib + PyYAML validator",
        "architecture.optionalSidecar": "Spring Boot 3 / JPA / Flyway / H2 or PostgreSQL (optional, not default startup)",
        "architecture.stateOwners": {
            "taskCatalog": "tasks/ and templates/ (filesystem)",
            "readinessGates": "evaluation_readiness.py",
            "scoreLedger": "SQLite WAL locally or optional relational sidecar",
            "councilTranscripts": "council_sessions (advisory only)",
        },
    }
    evidence.update(_readiness_facts(gates))
    if facts:
        for key, value in facts.items():
            evidence[f"facts.{key}"] = value
    return CouncilContext(
        goal=goal,
        intent="architecture_review",
        task_name=None,
        task_sha256=object_sha256({"goal": goal, "facts": dict(facts or {})}),
        candidate_sha256=None,
        readiness=gates,
        evidence=evidence,
        config=None,
    )
