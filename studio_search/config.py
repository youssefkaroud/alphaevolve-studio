"""Strict, side-effect-free parsing for per-task search configuration."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal

from .qubo import (
    MAX_GENETIC_EVALUATIONS,
    MAX_GENETIC_WORK,
    MAX_QAOA_QUBITS,
    MAX_QAOA_SHOTS,
    MAX_QAOA_WORK,
    QUBOProblem,
    genetic_work,
    qaoa_work,
)


@dataclass(frozen=True)
class CandidateSearchConfig:
    """Candidate-population strategy used by terminal AlphaEvolve runs."""

    method: Literal["upstream", "genetic"] = "upstream"
    population_size: int = 32
    tournament_size: int = 3
    elite_count: int = 2
    seed: int = 0


@dataclass(frozen=True)
class SolverConfig:
    """Local solver settings for a declarative binary quadratic task."""

    method: Literal["genetic", "qaoa", "hybrid"]
    problem: QUBOProblem
    seed: int = 0
    shots: int = 512
    grid_size: int = 8
    population_size: int = 96
    generations: int = 160


@dataclass(frozen=True)
class StudioSearchConfig:
    candidate_search: CandidateSearchConfig | None = None
    solver: SolverConfig | None = None


def parse_studio_search(task_config: Mapping[str, Any]) -> StudioSearchConfig | None:
    """Validate and parse the optional top-level ``studio_search`` mapping.

    A ``None`` result means the task uses the upstream database unchanged and
    has no local QUBO solver configured. This parser reads configuration only;
    it never imports or executes a task's candidate program.
    """
    if not isinstance(task_config, Mapping):
        raise ValueError("task configuration must be a mapping")
    raw = task_config.get("studio_search")
    if raw is None:
        return None
    if not isinstance(raw, Mapping):
        raise ValueError("studio_search must be a mapping")
    _reject_unknown(raw, {"candidate_search", "solver"}, "studio_search")

    candidate_raw = raw.get("candidate_search")
    candidate = _parse_candidate_search(candidate_raw) if candidate_raw is not None else None
    solver_raw = raw.get("solver")
    solver = _parse_solver(solver_raw) if solver_raw is not None else None
    if candidate is None and solver is None:
        raise ValueError("studio_search must configure candidate_search, solver, or both")
    return StudioSearchConfig(candidate_search=candidate, solver=solver)


def _parse_candidate_search(raw: Any) -> CandidateSearchConfig:
    if not isinstance(raw, Mapping):
        raise ValueError("studio_search.candidate_search must be a mapping")
    _reject_unknown(
        raw,
        {"method", "population_size", "tournament_size", "elite_count", "seed"},
        "studio_search.candidate_search",
    )
    method = raw.get("method", "upstream")
    if method not in ("upstream", "genetic"):
        raise ValueError("studio_search.candidate_search.method must be 'upstream' or 'genetic'")
    population_size = _integer(
        raw.get("population_size", 32), "studio_search.candidate_search.population_size", minimum=4, maximum=512
    )
    tournament_size = _integer(
        raw.get("tournament_size", 3), "studio_search.candidate_search.tournament_size", minimum=2, maximum=512
    )
    elite_count = _integer(
        raw.get("elite_count", 2), "studio_search.candidate_search.elite_count", minimum=1, maximum=511
    )
    seed = _integer(raw.get("seed", 0), "studio_search.candidate_search.seed", minimum=-(2**63), maximum=2**63 - 1)
    if method == "genetic":
        if tournament_size > population_size:
            raise ValueError("studio_search.candidate_search.tournament_size must not exceed population_size")
        if elite_count >= population_size:
            raise ValueError("studio_search.candidate_search.elite_count must be less than population_size")
    elif any(key in raw for key in ("population_size", "tournament_size", "elite_count", "seed")):
        raise ValueError("genetic population settings require candidate_search.method: genetic")
    return CandidateSearchConfig(
        method=method,
        population_size=population_size,
        tournament_size=tournament_size,
        elite_count=elite_count,
        seed=seed,
    )


def _parse_solver(raw: Any) -> SolverConfig:
    if not isinstance(raw, Mapping):
        raise ValueError("studio_search.solver must be a mapping")
    _reject_unknown(
        raw,
        {"method", "problem", "seed", "shots", "grid_size", "population_size", "generations"},
        "studio_search.solver",
    )
    method = raw.get("method")
    if method not in ("genetic", "qaoa", "hybrid"):
        raise ValueError("studio_search.solver.method must be 'genetic', 'qaoa', or 'hybrid'")
    problem_raw = raw.get("problem")
    if not isinstance(problem_raw, Mapping):
        raise ValueError("studio_search.solver.problem must be a QUBO mapping")
    try:
        problem = QUBOProblem.from_mapping(problem_raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"studio_search.solver.problem: {exc}") from exc
    if method in ("qaoa", "hybrid") and len(problem.variables) > MAX_QAOA_QUBITS:
        raise ValueError(
            f"studio_search.solver.method '{method}' supports at most {MAX_QAOA_QUBITS} QUBO variables"
        )
    seed = _integer(raw.get("seed", 0), "studio_search.solver.seed", minimum=-(2**63), maximum=2**63 - 1)
    shots = _integer(raw.get("shots", 512), "studio_search.solver.shots", minimum=1, maximum=MAX_QAOA_SHOTS)
    grid_size = _integer(raw.get("grid_size", 8), "studio_search.solver.grid_size", minimum=2, maximum=32)
    if method in ("qaoa", "hybrid") and qaoa_work(problem, grid_size * grid_size) > MAX_QAOA_WORK:
        raise ValueError(
            f"studio_search.solver QAOA workload is limited to {MAX_QAOA_WORK:,} steps "
            f"(state distributions x assignments x variables); this search needs "
            f"{qaoa_work(problem, grid_size * grid_size):,}. "
            "Use fewer variables or a smaller angle grid."
        )
    population_size = _integer(
        raw.get("population_size", 96), "studio_search.solver.population_size", minimum=4, maximum=1024
    )
    generations = _integer(
        raw.get("generations", 160), "studio_search.solver.generations", minimum=1, maximum=10_000
    )
    if method in ("genetic", "hybrid") and population_size * generations > MAX_GENETIC_EVALUATIONS:
        raise ValueError(
            f"studio_search.solver genetic workload is limited to {MAX_GENETIC_EVALUATIONS} candidate evaluations"
        )
    if method in ("genetic", "hybrid") and genetic_work(problem, population_size, generations) > MAX_GENETIC_WORK:
        raise ValueError(
            f"studio_search.solver genetic workload is limited to {MAX_GENETIC_WORK:,} steps "
            f"(candidates x (variables + pair weights)); this search needs "
            f"{genetic_work(problem, population_size, generations):,}. "
            "Use fewer pair weights, or a smaller population and fewer generations."
        )
    if method == "genetic" and ("shots" in raw or "grid_size" in raw):
        raise ValueError("QAOA settings shots and grid_size require solver.method: qaoa or hybrid")
    if method == "qaoa" and ("population_size" in raw or "generations" in raw):
        raise ValueError("genetic settings population_size and generations require solver.method: genetic or hybrid")
    return SolverConfig(
        method=method,
        problem=problem,
        seed=seed,
        shots=shots,
        grid_size=grid_size,
        population_size=population_size,
        generations=generations,
    )


def _integer(value: Any, label: str, *, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
        raise ValueError(f"{label} must be an integer from {minimum} to {maximum}")
    return value


def _reject_unknown(raw: Mapping[str, Any], allowed: set[str], label: str) -> None:
    unknown = set(raw) - allowed
    if unknown:
        names = ", ".join(sorted(str(key) for key in unknown))
        raise ValueError(f"{label} contains unsupported field(s): {names}")
