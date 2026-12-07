"""Tiny, dependency-free deep neuroevolution demonstration.

A real-valued genetic algorithm evolves every weight and bias in a two-hidden-
layer tanh network on the four-point XOR task. It is an instructional toy, not
an LLM trainer, production optimizer, or evidence of generalization.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass
from typing import Sequence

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

    def __post_init__(self) -> None:
        if self.population_size < 4:
            raise ValueError("population_size must be at least 4")
        if self.generations < 1:
            raise ValueError("generations must be at least 1")
        if not 2 <= self.tournament_size <= self.population_size:
            raise ValueError("tournament_size must be between 2 and population_size")
        if not 1 <= self.elites < self.population_size:
            raise ValueError("elites must be between 1 and population_size - 1")
        if not 0.0 <= self.mutation_probability <= 1.0:
            raise ValueError("mutation_probability must be between 0 and 1")
        if self.initial_mutation_sigma <= 0 or self.final_mutation_sigma <= 0:
            raise ValueError("mutation sigmas must be positive")
        if not math.isfinite(self.target_mean_squared_error) or self.target_mean_squared_error < 0:
            raise ValueError("target_mean_squared_error must be finite and non-negative")


@dataclass(frozen=True)
class EvolutionResult:
    """Best individual and a compact, reproducible run summary."""

    genome: tuple[float, ...]
    mean_squared_error: float
    correct_examples: int
    generations: int
    best_loss_by_generation: tuple[float, ...]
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
    """Evolve network weights locally; the same seed/config gives the same run."""
    if isinstance(seed, bool) or not isinstance(seed, int):
        raise ValueError("seed must be an integer")
    settings = config or EvolutionConfig()
    rng = random.Random(seed)
    population = [
        tuple(rng.uniform(-1.0, 1.0) for _ in range(PARAMETER_COUNT))
        for _ in range(settings.population_size)
    ]
    loss_history: list[float] = []

    for generation_index in range(settings.generations):
        ranked = sorted(
            ((score_network(genome), genome) for genome in population),
            key=lambda item: item[0],
        )
        best_loss, best_genome = ranked[0]
        loss_history.append(best_loss)
        correct = _accuracy(best_genome)
        completed_generations = generation_index + 1
        if best_loss <= settings.target_mean_squared_error and correct == len(XOR_EXAMPLES):
            return EvolutionResult(
                genome=tuple(best_genome),
                mean_squared_error=best_loss,
                correct_examples=correct,
                generations=completed_generations,
                best_loss_by_generation=tuple(loss_history),
                seed=seed,
            )

        next_population = [genome for _loss, genome in ranked[:settings.elites]]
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

    ranked = sorted(
        ((score_network(genome), genome) for genome in population),
        key=lambda item: item[0],
    )
    best_loss, best_genome = ranked[0]
    if not loss_history or best_loss < loss_history[-1]:
        loss_history.append(best_loss)
    return EvolutionResult(
        genome=tuple(best_genome),
        mean_squared_error=best_loss,
        correct_examples=_accuracy(best_genome),
        generations=settings.generations,
        best_loss_by_generation=tuple(loss_history),
        seed=seed,
    )
