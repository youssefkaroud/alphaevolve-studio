"""Tournament-selected, elitist population database for AlphaEvolve candidates.

This adapter deliberately leaves candidate generation and evaluation to the
existing AlphaEvolve LLM/diff and Docker-evaluator path. The genetic component
selects parent programs from a scored population; those selected programs are
passed to AlphaEvolve's existing prompt sampler as the root and alternate
parents. It never executes candidate code itself.
"""

from __future__ import annotations

import dataclasses
import math
import numbers
import random
from collections.abc import Mapping, Sequence
from typing import Any


class GeneticPopulationDatabase:
    """Maintain an elitist candidate population with tournament parent choice."""

    def __init__(
        self,
        initial_population: Sequence[Any],
        main_metric_name: str,
        *,
        population_size: int = 32,
        tournament_size: int = 3,
        elite_count: int = 2,
        seed: int = 0,
    ) -> None:
        _validate_settings(population_size, tournament_size, elite_count, seed)
        if not isinstance(main_metric_name, str) or not main_metric_name.strip():
            raise ValueError("main_metric_name must be a non-empty string")
        if not initial_population:
            raise ValueError("genetic candidate population must start with at least one program")
        self._main_metric_name = main_metric_name
        self._population_size = population_size
        self._tournament_size = tournament_size
        self._elite_count = elite_count
        self._rng = random.Random(seed)
        self._population: list[Any] = []
        self._best_programs_per_metric: dict[str, Any] = {}
        for program in initial_population:
            self.register_program(program)
        if not self._population:
            raise ValueError(
                f"initial population has no finite score for main metric {main_metric_name!r}"
            )

    def register_program(self, program: Any) -> None:
        """Add a scored offspring, preserve elites, and cap the population."""
        scores = getattr(program, "scores", None)
        if not isinstance(scores, Mapping):
            raise ValueError("candidate program must expose a scores mapping")
        self._update_metric_bests(program, scores)
        fitness = _finite_score(scores.get(self._main_metric_name))
        if fitness is None:
            return

        text = getattr(program, "text", None)
        if not isinstance(text, str):
            raise ValueError("candidate program must expose source text")
        normalized = _clear_sampling_metadata(program)
        existing_index = next(
            (index for index, candidate in enumerate(self._population) if candidate.text == text),
            None,
        )
        if existing_index is not None:
            if fitness <= self._fitness(self._population[existing_index]):
                return
            self._population.pop(existing_index)
        self._population.append(normalized)
        if len(self._population) > self._population_size:
            self._population = self._environmental_select(self._population)
        else:
            self._population.sort(key=self._fitness, reverse=True)

    def sample_programs(self, k: int = 5) -> Sequence[Any]:
        """Select distinct parents by fitness tournament for the LLM operator."""
        if isinstance(k, bool) or not isinstance(k, int) or k < 1:
            raise ValueError("k must be a positive integer")
        available = list(self._population)
        if not available:
            raise ValueError("genetic candidate population is empty")
        selected: list[Any] = []
        target = min(k, len(available))
        while len(selected) < target:
            contestant_count = min(self._tournament_size, len(available))
            contestants = self._rng.sample(available, contestant_count)
            best_fitness = max(self._fitness(program) for program in contestants)
            winners = [program for program in contestants if self._fitness(program) == best_fitness]
            winner = self._rng.choice(winners)
            selected.append(winner)
            available.remove(winner)
        return [
            dataclasses.replace(program, sampled_from="genetic_population", island_index=0)
            for program in selected
        ]

    def get_best_program(self) -> Any:
        """Return the highest-scoring program for AlphaEvolve's main metric."""
        try:
            return self._best_programs_per_metric[self._main_metric_name]
        except KeyError as exc:
            raise ValueError(f"no candidate has a score for {self._main_metric_name!r}") from exc

    def get_state(self) -> Mapping[str, Any]:
        """Return state compatible with the upstream database checkpoint hook."""
        return {
            "population": list(self._population),
            "best_programs_per_metric": dict(self._best_programs_per_metric),
            "rng_state": self._rng.getstate(),
        }

    def set_state(self, state: Mapping[str, Any]) -> None:
        """Restore the population and deterministic parent-selection stream."""
        population = state.get("population")
        best = state.get("best_programs_per_metric")
        rng_state = state.get("rng_state")
        if not isinstance(population, list) or not isinstance(best, Mapping) or rng_state is None:
            raise ValueError("invalid genetic candidate database state")
        self._population = list(population[: self._population_size])
        self._best_programs_per_metric = dict(best)
        self._rng.setstate(rng_state)

    def _update_metric_bests(self, program: Any, scores: Mapping[str, Any]) -> None:
        for metric, raw_score in scores.items():
            if not isinstance(metric, str):
                continue
            score = _finite_score(raw_score)
            if score is None:
                continue
            current = self._best_programs_per_metric.get(metric)
            current_score = _finite_score(current.scores.get(metric)) if current is not None else None
            if current is None or current_score is None or score > current_score:
                self._best_programs_per_metric[metric] = _clear_sampling_metadata(program)

    def _fitness(self, program: Any) -> float:
        score = _finite_score(program.scores.get(self._main_metric_name))
        return score if score is not None else -math.inf

    def _environmental_select(self, candidates: list[Any]) -> list[Any]:
        """Keep fixed elites and fill remaining slots by fitness tournaments."""
        ranked = sorted(candidates, key=self._fitness, reverse=True)
        elites = ranked[: self._elite_count]
        pool = ranked[self._elite_count:]
        survivors: list[Any] = []
        remaining_slots = self._population_size - len(elites)
        while pool and len(survivors) < remaining_slots:
            contestant_count = min(self._tournament_size, len(pool))
            contestants = self._rng.sample(pool, contestant_count)
            winner = max(contestants, key=self._fitness)
            survivors.append(winner)
            pool.remove(winner)
        return elites + survivors


def _finite_score(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, numbers.Real):
        return None
    score = float(value)
    return score if math.isfinite(score) else None


def _clear_sampling_metadata(program: Any) -> Any:
    try:
        return dataclasses.replace(program, sampled_from=None, island_index=None)
    except (TypeError, ValueError) as exc:
        raise ValueError("candidate programs must be dataclass records compatible with AlphaEvolve") from exc


def _validate_settings(population_size: Any, tournament_size: Any, elite_count: Any, seed: Any) -> None:
    if isinstance(population_size, bool) or not isinstance(population_size, int) or population_size < 4:
        raise ValueError("population_size must be an integer of at least 4")
    if isinstance(tournament_size, bool) or not isinstance(tournament_size, int):
        raise ValueError("tournament_size must be an integer")
    if not 2 <= tournament_size <= population_size:
        raise ValueError("tournament_size must be from 2 to population_size")
    if isinstance(elite_count, bool) or not isinstance(elite_count, int):
        raise ValueError("elite_count must be an integer")
    if not 1 <= elite_count < population_size:
        raise ValueError("elite_count must be from 1 to population_size - 1")
    if isinstance(seed, bool) or not isinstance(seed, int):
        raise ValueError("seed must be an integer")
