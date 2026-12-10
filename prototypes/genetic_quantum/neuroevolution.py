"""Tiny, dependency-free deep neuroevolution demonstration.

A real-valued genetic algorithm evolves every weight and bias in a two-hidden-
layer tanh network on the four-point XOR task. It is an instructional toy, not
an LLM trainer, production optimizer, or evidence of generalization.
"""

from __future__ import annotations

import math
import random
from collections.abc import Sequence
from dataclasses import dataclass

# Two hidden layers (4 units each), followed by one output. The 37 genes are
# row-major weights followed by biases for each layer.
LAYERS: tuple[tuple[int, int], ...] = ((2, 4), (4, 4), (4, 1))
XOR_EXAMPLES: tuple[tuple[tuple[float, float], float], ...] = (
    ((0.0, 0.0), -1.0),
    ((0.0, 1.0), 1.0),
    ((1.0, 0.0), 1.0),
    ((1.0, 1.0), -1.0),
)


def _layer_layout() -> tuple[tuple[int, int, int, int, int, int], ...]:
    layout = []
    offset = 0
    for n_inputs, n_outputs in LAYERS:
        weights_start = offset
        weights_end = weights_start + n_inputs * n_outputs
        biases_start = weights_end
        biases_end = biases_start + n_outputs
        layout.append(
            (weights_start, weights_end, biases_start, biases_end, n_inputs, n_outputs)
        )
        offset = biases_end
    return tuple(layout)


_LAYER_LAYOUT = _layer_layout()
PARAMETER_COUNT = _LAYER_LAYOUT[-1][3]


@dataclass(frozen=True)
class EvolutionConfig:
    """Bounded configuration for the small real-valued genetic algorithm."""

    population_size: int = 64
    generations: int = 100
    tournament_size: int = 3
    elites: int = 2
    mutation_probability: float = 0.12
    initial_mutation_sigma: float = 0.55
    final_mutation_sigma: float = 0.08
    target_mean_squared_error: float = 0.01
    # Optional diversity aid. Zero disables restarts and preserves the original
    # annealed-mutation baseline; a positive value injects random immigrants
    # after this many consecutive generations without a new best score.
    stagnation_patience: int = 0
    restart_fraction: float = 0.15
    restart_mutation_sigma: float = 1.1
    stop_on_target: bool = True

    def __post_init__(self) -> None:
        integer_fields = {
            "population_size": self.population_size,
            "generations": self.generations,
            "tournament_size": self.tournament_size,
            "elites": self.elites,
            "stagnation_patience": self.stagnation_patience,
        }
        if any(isinstance(value, bool) or not isinstance(value, int) for value in integer_fields.values()):
            raise ValueError("population, generation, tournament, elite, and patience settings must be integers")
        if self.population_size < 4:
            raise ValueError("population_size must be at least 4")
        if self.generations < 1:
            raise ValueError("generations must be at least 1")
        if not 2 <= self.tournament_size <= self.population_size:
            raise ValueError("tournament_size must be between 2 and population_size")
        if not 1 <= self.elites < self.population_size:
            raise ValueError("elites must be between 1 and population_size - 1")
        if self.stagnation_patience < 0:
            raise ValueError("stagnation_patience must be zero (disabled) or positive")
        if isinstance(self.mutation_probability, bool) or not math.isfinite(self.mutation_probability) or not 0.0 <= self.mutation_probability <= 1.0:
            raise ValueError("mutation_probability must be finite and between 0 and 1")
        sigmas = (self.initial_mutation_sigma, self.final_mutation_sigma, self.restart_mutation_sigma)
        if any(isinstance(value, bool) or not math.isfinite(value) or value <= 0 for value in sigmas):
            raise ValueError("mutation sigmas must be finite and positive")
        if isinstance(self.restart_fraction, bool) or not math.isfinite(self.restart_fraction) or not 0.0 < self.restart_fraction <= 1.0:
            raise ValueError("restart_fraction must be finite and in (0, 1]")
        if not isinstance(self.stop_on_target, bool):
            raise ValueError("stop_on_target must be a boolean")
        if (
            isinstance(self.target_mean_squared_error, bool)
            or not math.isfinite(self.target_mean_squared_error)
            or self.target_mean_squared_error < 0
        ):
            raise ValueError("target_mean_squared_error must be finite and non-negative")


@dataclass(frozen=True)
class EvolutionResult:
    """Best individual and a compact, reproducible run summary."""

    genome: tuple[float, ...]
    mean_squared_error: float
    correct_examples: int
    generations: int
    evaluations: int
    best_loss_by_generation: tuple[float, ...]
    stagnation_restart_generations: tuple[int, ...]
    seed: int


def predict(genome: Sequence[float], inputs: Sequence[float]) -> float:
    """Run one input through the fixed 2-4-4-1 tanh network."""
    if len(genome) != PARAMETER_COUNT:
        raise ValueError(f"expected {PARAMETER_COUNT} genes, got {len(genome)}")
    if len(inputs) != 2:
        raise ValueError("the XOR network expects exactly two input values")

    current = [float(value) for value in inputs]
    for weights_start, _weights_end, biases_start, _biases_end, n_inputs, n_outputs in _LAYER_LAYOUT:
        next_values = []
        for output_index in range(n_outputs):
            value = genome[biases_start + output_index]
            for input_index in range(n_inputs):
                weight_index = weights_start + input_index * n_outputs + output_index
                value += current[input_index] * genome[weight_index]
            next_values.append(math.tanh(value))
        current = next_values
    return current[0]


def score_network(genome: Sequence[float]) -> float:
    """Return mean squared error on the four fixed XOR examples (lower is better)."""
    if len(genome) != PARAMETER_COUNT:
        raise ValueError(f"expected {PARAMETER_COUNT} genes, got {len(genome)}")
    squared_error = sum(
        (predict(genome, inputs) - target) ** 2
        for inputs, target in XOR_EXAMPLES
    )
    return squared_error / len(XOR_EXAMPLES)


def _accuracy(genome: Sequence[float]) -> int:
    return sum(
        (predict(genome, inputs) >= 0.0) == (target > 0.0)
        for inputs, target in XOR_EXAMPLES
    )


def run_evolution(
    *, seed: int = 0, config: EvolutionConfig | None = None
) -> EvolutionResult:
    """Evolve network weights locally; the same seed/config gives the same run.

    ``stagnation_patience`` optionally enables a diversity aid: after a fixed
    number of generations without a new best score, replace a bounded fraction
    of the non-elite population with fresh random genomes and temporarily raise
    the mutation scale. It is an experimental search heuristic, not a guarantee
    of better scores.
    """
    if isinstance(seed, bool) or not isinstance(seed, int):
        raise ValueError("seed must be an integer")
    settings = config or EvolutionConfig()
    rng = random.Random(seed)

    def random_genome() -> tuple[float, ...]:
        return tuple(rng.uniform(-1.0, 1.0) for _ in range(PARAMETER_COUNT))

    population = [random_genome() for _ in range(settings.population_size)]
    loss_history: list[float] = []
    restart_generations: list[int] = []
    evaluations = 0
    best_loss = math.inf
    best_genome = population[0]
    stagnant_generations = 0
    completed_generations = 0

    for generation_index in range(settings.generations):
        ranked = sorted(
            ((score_network(genome), genome) for genome in population),
            key=lambda item: item[0],
        )
        evaluations += len(population)
        generation_best_loss, generation_best_genome = ranked[0]
        if generation_best_loss < best_loss - 1e-12:
            best_loss = generation_best_loss
            best_genome = generation_best_genome
            stagnant_generations = 0
        else:
            stagnant_generations += 1

        # Elitism makes this a global-best history, not just a per-generation
        # trace. It should remain monotone non-increasing.
        loss_history.append(best_loss)
        completed_generations = generation_index + 1
        correct = _accuracy(best_genome)
        if (
            settings.stop_on_target
            and best_loss <= settings.target_mean_squared_error
            and correct == len(XOR_EXAMPLES)
        ):
            break
        # Do not create an unscored final population: generations and evaluation
        # counts now describe exactly the populations included in the result.
        if completed_generations == settings.generations:
            break

        next_population = [genome for _loss, genome in ranked[:settings.elites]]
        restart_due = (
            settings.stagnation_patience > 0
            and stagnant_generations >= settings.stagnation_patience
        )
        if restart_due:
            available_slots = settings.population_size - len(next_population)
            immigrant_count = min(
                available_slots,
                max(1, math.ceil(available_slots * settings.restart_fraction)),
            )
            next_population.extend(random_genome() for _ in range(immigrant_count))
            restart_generations.append(completed_generations)
            stagnant_generations = 0

        # Restrict parent selection to the current better half, while keeping
        # tournament selection stochastic within that pool.
        parent_pool = ranked[: max(settings.tournament_size, settings.population_size // 2)]

        def select_parent() -> tuple[float, ...]:
            contestants = [rng.choice(parent_pool) for _ in range(settings.tournament_size)]
            return min(contestants, key=lambda item: item[0])[1]

        progress = generation_index / max(settings.generations - 1, 1)
        sigma = (
            settings.initial_mutation_sigma * (1.0 - progress)
            + settings.final_mutation_sigma * progress
        )
        if restart_due:
            sigma = max(sigma, settings.restart_mutation_sigma)
        while len(next_population) < settings.population_size:
            parent_a = select_parent()
            parent_b = select_parent()
            child = [
                parent_a[index] if rng.random() < 0.5 else parent_b[index]
                for index in range(PARAMETER_COUNT)
            ]
            for index in range(PARAMETER_COUNT):
                if rng.random() < settings.mutation_probability:
                    child[index] = max(-5.0, min(5.0, child[index] + rng.gauss(0.0, sigma)))
            next_population.append(tuple(child))
        population = next_population

    return EvolutionResult(
        genome=tuple(best_genome),
        mean_squared_error=best_loss,
        correct_examples=_accuracy(best_genome),
        generations=completed_generations,
        evaluations=evaluations,
        best_loss_by_generation=tuple(loss_history),
        stagnation_restart_generations=tuple(restart_generations),
        seed=seed,
    )
