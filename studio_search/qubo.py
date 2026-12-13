"""Binary quadratic search for Studio tasks, with genetic and QAOA solvers.

The three methods have different size limits, and they are limits of the
method rather than of the file format:

* the genetic search accepts up to ``MAX_VARIABLES`` variables and improves
  every candidate by local search, so nothing it returns is proven best;
* the exhaustive check enumerates every assignment, so it stays at
  ``MAX_EXACT_VARIABLES`` (each extra variable doubles its time);
* the p=1 simulator holds one amplitude per assignment, so it stays at
  ``MAX_QAOA_QUBITS`` variables and at ``MAX_QAOA_WORK`` steps per search.
"""

from __future__ import annotations

import bisect
import cmath
import math
import random
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal

MAX_QAOA_QUBITS = 20
MAX_VARIABLES = 5000
MAX_EXACT_VARIABLES = 20
MAX_QAOA_SHOTS = 100_000
#: State distributions a parameter search may compute, times (assignments x
#: variables) per distribution. One step touches one amplitude of one
#: variable, so this bounds the time of a search whatever the problem looks
#: like: about a minute for the largest search on the machine this was
#: measured on.
MAX_QAOA_WORK = 500_000_000
MAX_GENETIC_EVALUATIONS = 250_000
#: Candidates allowed, times (variables + pair weights) per candidate. Scoring
#: one candidate is linear in that size, so this bounds the time of a search
#: whatever the problem looks like: about a minute for the default 15,360
#: candidates on the machine this was measured on.
MAX_GENETIC_WORK = 500_000_000
#: Share of a search's work kept back for the exact block improvement that
#: closes the search: ``1 / _POLISH_SHARE`` of it, none for a tiny search.
_POLISH_SHARE = 8
#: Variables in one block that is re-solved by enumeration (2 ** 12 assignments).
_POLISH_BLOCK = 12


@dataclass(frozen=True)
class QUBOProblem:
    """A maximization problem of the form xᵀQx over binary variables."""

    name: str
    variables: tuple[str, ...]
    linear: tuple[float, ...]
    quadratic: tuple[tuple[int, int, float], ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError("QUBO problem name must be a non-empty string")
        variables = tuple(self.variables)
        if not variables or len(variables) > MAX_VARIABLES:
            raise ValueError(f"QUBO must define between 1 and {MAX_VARIABLES} variables")
        if any(not isinstance(name, str) or not name.strip() for name in variables):
            raise ValueError("QUBO variable names must be non-empty strings")
        if len(set(variables)) != len(variables):
            raise ValueError("QUBO variable names must be unique")
        linear_raw = tuple(self.linear)
        if len(linear_raw) != len(variables):
            raise ValueError("QUBO linear coefficient count must match the variable count")
        linear = tuple(_finite_number(value, "QUBO linear coefficient") for value in linear_raw)
        object.__setattr__(self, "variables", variables)

        normalized: list[tuple[int, int, float]] = []
        seen: set[tuple[int, int]] = set()
        for left, right, weight in self.quadratic:
            if (
                isinstance(left, bool)
                or not isinstance(left, int)
                or isinstance(right, bool)
                or not isinstance(right, int)
                or not 0 <= left < len(self.variables)
                or not 0 <= right < len(self.variables)
            ):
                raise ValueError("QUBO quadratic indices must refer to defined variables")
            if left == right:
                raise ValueError("QUBO diagonal terms belong in the linear coefficients")
            finite_weight = _finite_number(weight, "QUBO quadratic coefficient")
            pair = (min(left, right), max(left, right))
            if pair in seen:
                raise ValueError(f"duplicate QUBO quadratic term: {pair}")
            seen.add(pair)
            normalized.append((pair[0], pair[1], finite_weight))
        object.__setattr__(self, "linear", linear)
        object.__setattr__(self, "quadratic", tuple(sorted(normalized)))

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any]) -> QUBOProblem:
        """Build a problem from ``studio_search.solver.problem``."""
        if not isinstance(data, Mapping):
            raise ValueError("studio_search.solver.problem must be a mapping")
        unknown = set(data) - {"name", "variables", "linear", "quadratic"}
        if unknown:
            raise ValueError(f"unsupported QUBO field(s): {', '.join(sorted(str(key) for key in unknown))}")
        variables_raw = data.get("variables")
        if not isinstance(variables_raw, (list, tuple)):
            raise ValueError("variables must be a list")
        variables = tuple(variables_raw)
        if any(not isinstance(name, str) or not name.strip() for name in variables):
            raise ValueError("QUBO variable names must be non-empty strings")
        index_by_name = {name: index for index, name in enumerate(variables)}
        if len(index_by_name) != len(variables):
            raise ValueError("QUBO variable names must be unique")

        linear_raw = data.get("linear", {})
        if not isinstance(linear_raw, Mapping):
            raise ValueError("linear coefficients must be a mapping")
        unknown_linear = set(linear_raw) - set(index_by_name)
        if unknown_linear:
            labels = ", ".join(sorted(str(name) for name in unknown_linear))
            raise ValueError(f"unknown linear QUBO variable(s): {labels}")
        linear = tuple(_finite_number(linear_raw.get(name, 0.0), f"linear.{name}") for name in variables)

        quadratic_raw = data.get("quadratic", [])
        if not isinstance(quadratic_raw, (list, tuple)):
            raise ValueError("quadratic terms must be a list of [var_a, var_b, coefficient]")
        quadratic: list[tuple[int, int, float]] = []
        for term in quadratic_raw:
            if isinstance(term, Mapping):
                unknown_term_fields = set(term) - {"left", "right", "weight"}
                if unknown_term_fields:
                    fields = ", ".join(sorted(str(field) for field in unknown_term_fields))
                    raise ValueError(f"unsupported quadratic term field(s): {fields}")
                left_name, right_name, weight = term.get("left"), term.get("right"), term.get("weight")
            elif isinstance(term, (list, tuple)) and len(term) == 3:
                left_name, right_name, weight = term
            else:
                raise ValueError("each quadratic term must be [var_a, var_b, coefficient]")
            if (
                not isinstance(left_name, str)
                or left_name not in index_by_name
                or not isinstance(right_name, str)
                or right_name not in index_by_name
            ):
                raise ValueError(f"unknown variable in quadratic term: {left_name!r}, {right_name!r}")
            quadratic.append(
                (index_by_name[left_name], index_by_name[right_name], _finite_number(weight, "quadratic weight"))
            )

        name = data.get("name", "qubo-task")
        if not isinstance(name, str) or not name.strip():
            raise ValueError("QUBO problem name must be a non-empty string")
        return cls(
            name=name,
            variables=variables,
            linear=linear,
            quadratic=tuple(quadratic),
        )

    def score(self, bitstring: str) -> float:
        """Return the objective value for a 0/1 assignment."""
        if (
            not isinstance(bitstring, str)
            or len(bitstring) != len(self.variables)
            or any(bit not in "01" for bit in bitstring)
        ):
            raise ValueError("assignment must contain one 0/1 bit per QUBO variable")
        selected = [bit == "1" for bit in bitstring]
        value = sum(coefficient for flag, coefficient in zip(selected, self.linear) if flag)
        value += sum(weight for left, right, weight in self.quadratic if selected[left] and selected[right])
        if not math.isfinite(value):
            raise ValueError("QUBO objective overflows floating-point range")
        return float(value)


def _finite_number(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{label} must be a finite number")
    try:
        converted = float(value)
    except (OverflowError, ValueError) as exc:
        raise ValueError(f"{label} must be a finite number") from exc
    if not math.isfinite(converted):
        raise ValueError(f"{label} must be a finite number")
    return converted


@dataclass(frozen=True)
class QUBOSolution:
    method: str
    bitstring: str
    selected_variables: tuple[str, ...]
    objective: float
    evaluations: int
    generations: int = 0
    qaoa_parameters: tuple[float, ...] = ()
    qaoa_expected_objective: float | None = None
    qaoa_sampled_mean: float | None = None
    sample_counts: tuple[tuple[str, int], ...] = ()
    exact_objective: float | None = None
    exact_bitstrings: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "method": self.method,
            "bitstring": self.bitstring,
            "selected_variables": list(self.selected_variables),
            "objective": self.objective,
            "evaluations": self.evaluations,
            "generations": self.generations,
            "qaoa_parameters": list(self.qaoa_parameters),
            "qaoa_expected_objective": self.qaoa_expected_objective,
            "qaoa_sampled_mean": self.qaoa_sampled_mean,
            "sample_counts": dict(self.sample_counts),
            "exact_objective": self.exact_objective,
            "exact_bitstrings": list(self.exact_bitstrings),
        }


def exact_solve(
    problem: QUBOProblem, *, max_variables: int = MAX_EXACT_VARIABLES
) -> tuple[float, tuple[str, ...], int]:
    """Exhaustively solve a bounded instance for verification and baselines.

    Enumerates in Gray-code order so consecutive assignments differ by a single
    bit, and maintains a running objective. Flipping bit ``k`` changes the
    objective by ``(1 - 2*b_k) * field[k]``, where ``field[k]`` holds the linear
    coefficient plus the contribution of every currently set neighbour. After
    the flip only the neighbours' fields need updating, so each step costs
    ``O(degree)`` instead of the ``O(terms)`` full re-evaluation it replaces.

    Bit ``k`` here counts from the least-significant end, while ``format`` emits
    the assignment most-significant first, so variable ``i`` lives at bit
    ``n - 1 - i``. Ties keep the same ``1e-12`` absolute tolerance and the same
    enumeration order as the exhaustive scan, so the reported optimal set is
    identical.
    """
    if isinstance(max_variables, bool) or not isinstance(max_variables, int) or max_variables < 1:
        raise ValueError("max_variables must be a positive integer")
    n = len(problem.variables)
    if n > max_variables:
        raise ValueError(f"exact QUBO solver supports at most {max_variables} variables")

    neighbours: list[list[tuple[int, float]]] = [[] for _ in range(n)]
    for left, right, weight in problem.quadratic:
        neighbours[left].append((right, weight))
        neighbours[right].append((left, weight))

    field = [problem.linear[n - 1 - k] for k in range(n)]
    bits = [0] * n
    objective = 0.0
    best_score = -math.inf
    best: list[int] = []
    previous = 0
    assignment_count = 1 << n

    for index in range(assignment_count):
        gray = index ^ (index >> 1)
        if index:
            flipped = (gray ^ previous).bit_length() - 1
            objective += (1 - 2 * bits[flipped]) * field[flipped]
            bits[flipped] ^= 1
            sign = 1.0 if bits[flipped] else -1.0
            variable = n - 1 - flipped
            for other, weight in neighbours[variable]:
                field[n - 1 - other] += sign * weight
        previous = gray
        if objective > best_score + 1e-12:
            best_score, best = objective, [gray]
        elif abs(objective - best_score) <= 1e-12:
            best.append(gray)

    return best_score, tuple(format(assignment, f"0{n}b") for assignment in best), assignment_count


def _flip_bit(
    bits: list[int], field: list[float], objective: float, index: int, neighbours: list[list[tuple[int, float]]]
) -> float:
    """Flip one variable and keep the field and the objective in step."""
    if bits[index]:
        objective -= field[index]
        sign = -1.0
    else:
        objective += field[index]
        sign = 1.0
    bits[index] ^= 1
    for other, weight in neighbours[index]:
        field[other] += sign * weight
    return objective


def _improve_block(
    bits: list[int],
    field: list[float],
    objective: float,
    seed: int,
    neighbours: list[list[tuple[int, float]]],
    steps: int,
    block_size: int,
    tolerance: float,
) -> tuple[float, int, list[int]]:
    """Re-solve the block of variables around ``seed`` exactly, holding the rest fixed.

    The block grows from ``seed`` along the pair weights. With every variable
    outside it held as it is, the block is a QUBO of its own whose linear
    weights are the current fields minus what the set variables inside the
    block contribute. Enumerating that in Gray-code order finds every
    assignment of the block that beats the current one, including the ones no
    single flip can reach, such as moving two defects at once.

    Returns the objective after the block, the steps spent and the variables
    the block flipped, which is empty when the block was left alone, including
    when it does not fit in ``steps``.
    """
    block = [seed]
    inside = {seed}
    position = 0
    while position < len(block) and len(block) < block_size:
        for other, _weight in neighbours[block[position]]:
            if other not in inside:
                inside.add(other)
                block.append(other)
                if len(block) == block_size:
                    break
        position += 1
    width = len(block)
    slot = {variable: index for index, variable in enumerate(block)}
    reduced: list[float] = []
    local: list[list[tuple[int, float]]] = [[] for _ in range(width)]
    spent = 0
    for index, variable in enumerate(block):
        value = field[variable]
        for other, weight in neighbours[variable]:
            other_index = slot.get(other)
            if other_index is not None:
                local[index].append((other_index, weight))
                if bits[other]:
                    value -= weight
        reduced.append(value)
        spent += 1 + len(neighbours[variable])
    current = 0.0
    for index, variable in enumerate(block):
        if bits[variable]:
            current += reduced[index]
            for other_index, weight in local[index]:
                if other_index > index and bits[block[other_index]]:
                    current += weight

    block_field = reduced[:]
    walk = [0] * width
    value = 0.0
    best_value = -math.inf
    best_walk = 0
    previous = 0
    for step in range(1 << width):
        gray = step ^ (step >> 1)
        if step:
            flipped = (gray ^ previous).bit_length() - 1
            if spent + 1 + len(local[flipped]) > steps:
                return objective, spent, []
            spent += 1 + len(local[flipped])
            value += (1 - 2 * walk[flipped]) * block_field[flipped]
            walk[flipped] ^= 1
            sign = 1.0 if walk[flipped] else -1.0
            for other_index, weight in local[flipped]:
                block_field[other_index] += sign * weight
        previous = gray
        if value > best_value + tolerance:
            best_value, best_walk = value, gray
    if best_value <= current + tolerance:
        return objective, spent, []
    moved = [variable for index, variable in enumerate(block) if ((best_walk >> index) & 1) != bits[variable]]
    if spent + sum(1 + len(neighbours[variable]) for variable in moved) > steps:
        return objective, spent, []
    for variable in moved:
        objective = _flip_bit(bits, field, objective, variable, neighbours)
        spent += 1 + len(neighbours[variable])
    return objective, spent, moved


def solve_genetic(
    problem: QUBOProblem,
    *,
    seed: int = 0,
    population_size: int = 96,
    generations: int = 160,
    tournament_size: int = 3,
    elites: int = 2,
    mutation_probability: float = 0.04,
) -> QUBOSolution:
    """Use a memetic genetic algorithm to optimize a task-defined QUBO.

    A candidate is the crossover of two tournament-selected parents, a few
    random bit flips, and a first-improvement descent that keeps flipping a
    single bit while that flip improves the objective. The descent is what
    makes the search hold up on a large pool of variables: the crossover child
    of two unrelated parents is close to random, while a descended child is a
    local optimum, so the population improves from one generation to the next
    instead of drifting around the average.

    The search is bounded by work, not by a generation count.
    ``genetic_work(problem, population_size, generations)`` is the number of
    steps it may spend, where one step touches one variable or one pair
    weight. ``evaluations`` counts the candidates it built, so it is at most
    ``population_size * generations`` and usually lower, because improving a
    candidate costs more than scoring it once.
    """
    _validate_search_settings(
        population_size,
        generations,
        tournament_size,
        elites,
        mutation_probability,
        len(problem.variables) + len(problem.quadratic),
    )
    if isinstance(seed, bool) or not isinstance(seed, int):
        raise ValueError("seed must be an integer")
    rng = random.Random(seed)
    randrange = rng.randrange
    n = len(problem.variables)
    linear = list(problem.linear)
    quadratic = problem.quadratic
    neighbours: list[list[tuple[int, float]]] = [[] for _ in range(n)]
    for left, right, weight in quadratic:
        neighbours[left].append((right, weight))
        neighbours[right].append((left, weight))
    degree = [len(items) for items in neighbours]
    budget = population_size * generations * (n + len(quadratic))
    polish_reserve = budget // _POLISH_SHARE if budget >= 1 << 20 else 0
    search_budget = budget - polish_reserve
    # A gain smaller than this is rounding noise for the coefficients in play.
    scale = max(
        1.0,
        max((abs(value) for value in linear), default=0.0),
        max((abs(weight) for _left, _right, weight in quadratic), default=0.0),
    )
    tolerance = 1e-9 * scale
    work = 0

    def build(bits: list[int]) -> tuple[list[float], float]:
        """Return the field of every variable and the objective of ``bits``.

        The field of a variable is its own weight plus the weight of every
        pair it shares with a set variable, so flipping the variable changes
        the objective by exactly its field.
        """
        nonlocal work
        field = linear[:]
        for left, right, weight in quadratic:
            if bits[left]:
                field[right] += weight
            if bits[right]:
                field[left] += weight
        objective = 0.0
        for index in range(n):
            if bits[index]:
                objective += linear[index] + field[index]
        work += 2 * n + len(quadratic)
        return field, objective * 0.5

    def descend(bits: list[int], field: list[float], objective: float, queue: list[int], limit: int) -> float:
        """Flip bits while one flip improves the objective, and return the objective.

        Stops early when the next flip would take the search past ``limit``.
        """
        nonlocal work
        position = 0
        while position < len(queue):
            if work >= limit:
                break
            index = queue[position]
            position += 1
            work += 1
            value = field[index]
            if bits[index]:
                if value > -tolerance:
                    continue
                gain = -value
            else:
                if value < tolerance:
                    continue
                gain = value
            if work + degree[index] > limit:
                break
            objective += gain
            bits[index] ^= 1
            sign = 1.0 if bits[index] else -1.0
            for other, weight in neighbours[index]:
                field[other] += sign * weight
                queue.append(other)
            work += degree[index]
        return objective

    def kick(bits: list[int], field: list[float], objective: float, count: int) -> float:
        """Flip ``count`` random bits, then descend from the variables they touch."""
        nonlocal work
        queue: list[int] = []
        for _ in range(count):
            index = randrange(n)
            if work + 1 + degree[index] > search_budget:
                break
            if bits[index]:
                objective -= field[index]
                sign = -1.0
            else:
                objective += field[index]
                sign = 1.0
            bits[index] ^= 1
            for other, weight in neighbours[index]:
                field[other] += sign * weight
                queue.append(other)
            work += 1 + degree[index]
        return descend(bits, field, objective, queue, search_budget)

    def polish(bits: list[int], field: list[float], objective: float, reserve: int) -> float:
        """Spend ``reserve`` steps re-solving small blocks around the best candidate."""
        nonlocal work
        limit = work + reserve
        block_cost = (1 + (1 << _POLISH_BLOCK)) * (1 + 2.0 * len(quadratic) / n)
        stride = max(1, math.ceil(n * block_cost / reserve))
        offset = 0
        improved = True
        while improved and work < limit:
            improved = False
            for seed in range(offset, n, stride):
                if work + block_cost > limit:
                    break
                objective, spent, moved = _improve_block(
                    bits, field, objective, seed, neighbours, limit - work, _POLISH_BLOCK, tolerance
                )
                work += spent
                if moved:
                    improved = True
                    # The variables next to a changed block may now be worth flipping.
                    touched = [other for index in moved for other, _weight in neighbours[index]]
                    objective = descend(bits, field, objective, touched, limit)
            offset = (offset + stride // 2) % stride
        return objective

    population: list[list[int]] = []
    fields: list[list[float]] = []
    objectives: list[float] = []
    evaluations = 0
    build_cost = 2 * n + len(quadratic)
    for _ in range(population_size):
        if population and work + build_cost > search_budget:
            break
        bits = [rng.getrandbits(1) for _ in range(n)]
        field, objective = build(bits)
        objective = descend(bits, field, objective, list(range(n)), search_budget)
        population.append(bits)
        fields.append(field)
        objectives.append(objective)
        evaluations += 1

    size = len(population)
    keep = max(1, min(elites, size - 1))
    probability = float(mutation_probability)
    flips = max(1, round(probability * n)) if probability > 0.0 and n > 1 else 0
    kick_flips = max(2, flips)

    def tournament() -> int:
        best = randrange(size)
        for _ in range(tournament_size - 1):
            challenger = randrange(size)
            if objectives[challenger] > objectives[best]:
                best = challenger
        return best

    # The least one child costs: the copy, the build, and one pass over every variable.
    child_cost = 4 * n + len(quadratic)
    completed_generations = 0
    exhausted = False
    while not exhausted and completed_generations < generations:
        ranked = sorted(range(size), key=objectives.__getitem__, reverse=True)
        next_population = [population[index] for index in ranked[:keep]]
        next_fields = [fields[index] for index in ranked[:keep]]
        next_objectives = [objectives[index] for index in ranked[:keep]]
        for _ in range(size - keep):
            if work + child_cost > search_budget:
                exhausted = True
                break
            left, right = tournament(), tournament()
            point = randrange(1, n) if n > 1 else 1
            bits = population[left][:point] + population[right][point:]
            for _ in range(flips):
                bits[randrange(n)] ^= 1
            work += n + flips
            field, objective = build(bits)
            objective = descend(bits, field, objective, list(range(n)), search_budget)
            # A child that the descent returned to one of its parents adds nothing
            # to the population; perturb it once so the search keeps moving.
            if bits == population[left] or bits == population[right]:
                objective = kick(bits, field, objective, kick_flips)
            next_population.append(bits)
            next_fields.append(field)
            next_objectives.append(objective)
            evaluations += 1
        if exhausted:
            # The budget ran out mid-generation: keep the best of both generations.
            pool = population + next_population
            pool_fields = fields + next_fields
            pool_objectives = objectives + next_objectives
            ranked = sorted(range(len(pool)), key=pool_objectives.__getitem__, reverse=True)[:size]
            population = [pool[index] for index in ranked]
            fields = [pool_fields[index] for index in ranked]
            objectives = [pool_objectives[index] for index in ranked]
            break
        population, fields, objectives = next_population, next_fields, next_objectives
        completed_generations += 1

    best = max(range(size), key=objectives.__getitem__)
    bits = population[best]
    bitstring = "".join("1" if bit else "0" for bit in bits)
    if polish_reserve:
        # The block improvement works on running values; score its result from
        # scratch and keep it only if it really is at least as good.
        polished = bits[:]
        polish(polished, fields[best], objectives[best], polish_reserve)
        polished_string = "".join("1" if bit else "0" for bit in polished)
        if problem.score(polished_string) >= problem.score(bitstring):
            bitstring = polished_string
    exact = _optional_exact(problem)
    return QUBOSolution(
        method="genetic",
        bitstring=bitstring,
        selected_variables=tuple(name for name, bit in zip(problem.variables, bitstring) if bit == "1"),
        objective=problem.score(bitstring),
        evaluations=evaluations,
        generations=completed_generations,
        exact_objective=exact[0] if exact else None,
        exact_bitstrings=exact[1] if exact else (),
    )


def genetic_work(problem: QUBOProblem, population_size: int, generations: int) -> int:
    """The most steps one genetic search may take: candidates allowed, times the size of a score.

    Building and scoring a candidate walks every variable and every pair
    weight once, so this is what bounds the running time, not the variable
    count alone.
    """
    return population_size * generations * (len(problem.variables) + len(problem.quadratic))


def _refuse_excess_work(work: int) -> None:
    if work > MAX_GENETIC_WORK:
        raise ValueError(
            f"genetic search is limited to {MAX_GENETIC_WORK:,} steps "
            f"(candidates x (variables + pair weights)); this search needs {work:,}. "
            "Use fewer pair weights, or a smaller population and fewer generations."
        )


def check_genetic_work(problem: QUBOProblem, population_size: int, generations: int) -> None:
    """Refuse a search that would run for an unreasonable time, and say why."""
    _refuse_excess_work(genetic_work(problem, population_size, generations))


def _validate_search_settings(
    population_size: int,
    generations: int,
    tournament_size: int,
    elites: int,
    mutation_probability: float,
    size: int = 0,
) -> None:
    integers = (population_size, generations, tournament_size, elites)
    if any(isinstance(value, bool) or not isinstance(value, int) for value in integers):
        raise ValueError("genetic search sizes must be integers")
    if population_size < 4 or generations < 1:
        raise ValueError("population_size must be at least 4 and generations at least 1")
    if population_size * generations > MAX_GENETIC_EVALUATIONS:
        raise ValueError(f"genetic search is limited to {MAX_GENETIC_EVALUATIONS} candidate evaluations")
    _refuse_excess_work(population_size * generations * size)
    if not 2 <= tournament_size <= population_size:
        raise ValueError("tournament_size must be between 2 and population_size")
    if not 1 <= elites < population_size:
        raise ValueError("elites must be between 1 and population_size - 1")
    if isinstance(mutation_probability, bool) or not isinstance(mutation_probability, (int, float)):
        raise ValueError("mutation_probability must be finite and between 0 and 1")
    try:
        probability = float(mutation_probability)
    except (OverflowError, ValueError) as exc:
        raise ValueError("mutation_probability must be finite and between 0 and 1") from exc
    if not math.isfinite(probability) or not 0.0 <= probability <= 1.0:
        raise ValueError("mutation_probability must be finite and between 0 and 1")


@dataclass(frozen=True)
class QAOAParameters:
    gammas: tuple[float, ...]
    betas: tuple[float, ...]

    def __post_init__(self) -> None:
        gammas, betas = tuple(self.gammas), tuple(self.betas)
        if not gammas or len(gammas) != len(betas):
            raise ValueError("QAOA needs equally sized, non-empty gamma and beta vectors")
        try:
            valid = all(
                not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(float(value))
                for value in (*gammas, *betas)
            )
        except OverflowError:
            valid = False
        if not valid:
            raise ValueError("QAOA angles must be finite numbers")
        object.__setattr__(self, "gammas", tuple(float(value) for value in gammas))
        object.__setattr__(self, "betas", tuple(float(value) for value in betas))


@dataclass(frozen=True)
class QAOASampleResult:
    counts: Mapping[str, int]
    sampled_mean_objective: float
    exact_mean_objective: float
    best_sample: str
    best_sample_objective: float


def qaoa_work(problem: QUBOProblem, distributions: int) -> int:
    """Steps a QAOA search takes: state distributions, times assignments x variables.

    One distribution touches every amplitude once per variable, so this is
    what bounds the running time, not the variable count alone.
    """
    return distributions * (1 << len(problem.variables)) * len(problem.variables)


def _refuse_excess_qaoa_work(problem: QUBOProblem, distributions: int) -> None:
    work = qaoa_work(problem, distributions)
    if work > MAX_QAOA_WORK:
        raise ValueError(
            f"local QAOA is limited to {MAX_QAOA_WORK:,} steps "
            f"(state distributions x assignments x variables); this search needs {work:,}. "
            "Use fewer variables or a smaller angle grid."
        )


def _objective_table(problem: QUBOProblem) -> tuple[list[float], list[float]]:
    """Return the objective of every assignment, and the same scaled to [0, 1].

    Walks the assignments in Gray-code order and keeps a running objective, as
    ``exact_solve`` does, so the table costs one step per assignment and per
    pair weight instead of a full score for each of the ``2**n`` assignments.
    Entry ``k`` belongs to the assignment whose variable ``i`` is bit
    ``n - 1 - i``, which is the order ``format(k, f"0{n}b")`` prints.
    """
    n = len(problem.variables)
    neighbours: list[list[tuple[int, float]]] = [[] for _ in range(n)]
    for left, right, weight in problem.quadratic:
        neighbours[left].append((right, weight))
        neighbours[right].append((left, weight))

    field = [problem.linear[n - 1 - k] for k in range(n)]
    bits = [0] * n
    objectives = [0.0] * (1 << n)
    objective = 0.0
    previous = 0
    for index in range(1 << n):
        gray = index ^ (index >> 1)
        if index:
            flipped = (gray ^ previous).bit_length() - 1
            objective += (1 - 2 * bits[flipped]) * field[flipped]
            bits[flipped] ^= 1
            sign = 1.0 if bits[flipped] else -1.0
            variable = n - 1 - flipped
            for other, weight in neighbours[variable]:
                field[n - 1 - other] += sign * weight
        previous = gray
        objectives[gray] = objective

    low, high = min(objectives), max(objectives)
    if not math.isfinite(low) or not math.isfinite(high):
        raise ValueError("QUBO objective overflows floating-point range")
    span = high - low
    if not math.isfinite(span):
        raise ArithmeticError("QUBO objective range overflows floating-point range")
    # Offset and scale only change a global phase and the effective gamma.
    # Keeping costs in [0, 1] makes the bounded angle grid comparable across tasks.
    costs = [(value - low) / span if span else 0.0 for value in objectives]
    return objectives, costs


def _state_distribution(
    problem: QUBOProblem,
    parameters: QAOAParameters,
    table: tuple[list[float], list[float]] | None = None,
) -> tuple[list[float], list[complex], float]:
    """Return the objectives, the final state and the expected objective.

    ``table`` is the output of ``_objective_table`` for this problem; pass it
    when several parameter sets are tried on one problem, so the objectives
    are walked once and not once per parameter set.
    """
    n = len(problem.variables)
    if n > MAX_QAOA_QUBITS:
        raise ValueError(f"local QAOA supports at most {MAX_QAOA_QUBITS} variables")
    objectives, costs = table if table is not None else _objective_table(problem)
    dimension = 1 << n
    state = [complex(1.0 / math.sqrt(dimension), 0.0)] * dimension

    for gamma, beta in zip(parameters.gammas, parameters.betas):
        state = [value * cmath.exp(-1j * gamma * cost) for value, cost in zip(state, costs)]
        cosine, minus_i_sine = math.cos(beta), -1j * math.sin(beta)
        for qubit in range(n):
            mask = 1 << (n - 1 - qubit)
            for index in range(dimension):
                if index & mask:
                    continue
                other = index | mask
                zero, one = state[index], state[other]
                state[index] = cosine * zero + minus_i_sine * one
                state[other] = minus_i_sine * zero + cosine * one

    total = 0.0
    expectation = 0.0
    for value, objective in zip(state, objectives):
        probability = value.real * value.real + value.imag * value.imag
        total += probability
        expectation += probability * objective
    if not math.isfinite(total) or total <= 0:
        raise ArithmeticError("QAOA state has an invalid probability mass")
    return objectives, state, expectation / total


def evaluate_qaoa(
    problem: QUBOProblem,
    parameters: QAOAParameters,
    *,
    shots: int = 512,
    seed: int = 0,
) -> QAOASampleResult:
    if isinstance(shots, bool) or not isinstance(shots, int) or not 1 <= shots <= MAX_QAOA_SHOTS:
        raise ValueError(f"shots must be an integer from 1 to {MAX_QAOA_SHOTS}")
    if isinstance(seed, bool) or not isinstance(seed, int):
        raise ValueError("seed must be an integer")
    _refuse_excess_qaoa_work(problem, len(parameters.gammas))
    objectives, state, exact_mean = _state_distribution(problem, parameters)
    width = len(problem.variables)
    cumulative: list[float] = []
    running = 0.0
    for value in state:
        running += value.real * value.real + value.imag * value.imag
        cumulative.append(running)
    if not math.isfinite(running) or running <= 0:
        raise ArithmeticError("QAOA state has an invalid probability mass")
    cumulative[-1] = running
    rng = random.Random(seed)
    counts: dict[int, int] = {}
    for _ in range(shots):
        index = min(bisect.bisect_left(cumulative, rng.random() * running), len(cumulative) - 1)
        counts[index] = counts.get(index, 0) + 1
    sampled_mean = sum(count * objectives[index] for index, count in counts.items()) / shots
    best_index = max(counts, key=lambda index: (objectives[index], counts[index], index))
    best_sample = format(best_index, f"0{width}b")
    return QAOASampleResult(
        counts={format(index, f"0{width}b"): count for index, count in counts.items()},
        sampled_mean_objective=sampled_mean,
        exact_mean_objective=exact_mean,
        best_sample=best_sample,
        best_sample_objective=problem.score(best_sample),
    )


def _grid_search_qaoa_p1(problem: QUBOProblem, grid_size: int) -> tuple[QAOAParameters, float, int]:
    if isinstance(grid_size, bool) or not isinstance(grid_size, int) or not 2 <= grid_size <= 32:
        raise ValueError("QAOA grid_size must be an integer from 2 to 32")
    if len(problem.variables) > MAX_QAOA_QUBITS:
        raise ValueError(f"local QAOA supports at most {MAX_QAOA_QUBITS} variables")
    _refuse_excess_qaoa_work(problem, grid_size * grid_size)
    table = _objective_table(problem)
    best_parameters: QAOAParameters | None = None
    best_expectation = -math.inf
    evaluations = 0
    for gamma_index in range(grid_size):
        gamma = 2.0 * math.pi * gamma_index / grid_size
        for beta_index in range(grid_size):
            beta = math.pi * beta_index / grid_size
            parameters = QAOAParameters(gammas=(gamma,), betas=(beta,))
            _objectives, _state, expectation = _state_distribution(problem, parameters, table)
            evaluations += 1
            if expectation > best_expectation + 1e-12:
                best_parameters, best_expectation = parameters, expectation
    if best_parameters is None:
        raise ArithmeticError("QAOA parameter search returned no result")
    return best_parameters, best_expectation, evaluations


def solve_qaoa(
    problem: QUBOProblem,
    *,
    seed: int = 0,
    shots: int = 512,
    grid_size: int = 8,
) -> QUBOSolution:
    if isinstance(shots, bool) or not isinstance(shots, int) or not 1 <= shots <= MAX_QAOA_SHOTS:
        raise ValueError(f"shots must be an integer from 1 to {MAX_QAOA_SHOTS}")
    if isinstance(seed, bool) or not isinstance(seed, int):
        raise ValueError("seed must be an integer")
    parameters, expected, grid_evaluations = _grid_search_qaoa_p1(problem, grid_size)
    sampled = evaluate_qaoa(problem, parameters, shots=shots, seed=seed)
    exact = _optional_exact(problem)
    return QUBOSolution(
        method="qaoa-statevector-p1",
        bitstring=sampled.best_sample,
        selected_variables=tuple(name for name, bit in zip(problem.variables, sampled.best_sample) if bit == "1"),
        objective=sampled.best_sample_objective,
        evaluations=grid_evaluations + shots,
        qaoa_parameters=parameters.gammas + parameters.betas,
        qaoa_expected_objective=expected,
        qaoa_sampled_mean=sampled.sampled_mean_objective,
        sample_counts=tuple(sorted(sampled.counts.items())),
        exact_objective=exact[0] if exact else None,
        exact_bitstrings=exact[1] if exact else (),
    )


def solve_hybrid(
    problem: QUBOProblem,
    *,
    seed: int = 0,
    shots: int = 512,
    grid_size: int = 8,
    population_size: int = 96,
    generations: int = 160,
) -> QUBOSolution:
    _validate_search_settings(
        population_size,
        generations,
        3,
        2,
        0.04,
        len(problem.variables) + len(problem.quadratic),
    )
    if isinstance(seed, bool) or not isinstance(seed, int):
        raise ValueError("seed must be an integer")
    if isinstance(shots, bool) or not isinstance(shots, int) or not 1 <= shots <= MAX_QAOA_SHOTS:
        raise ValueError(f"shots must be an integer from 1 to {MAX_QAOA_SHOTS}")
    if isinstance(grid_size, bool) or not isinstance(grid_size, int) or not 2 <= grid_size <= 32:
        raise ValueError("QAOA grid_size must be an integer from 2 to 32")
    if len(problem.variables) > MAX_QAOA_QUBITS:
        raise ValueError(f"local QAOA supports at most {MAX_QAOA_QUBITS} variables")
    genetic = solve_genetic(
        problem,
        seed=seed,
        population_size=population_size,
        generations=generations,
    )
    qaoa = solve_qaoa(problem, seed=seed + 1, shots=shots, grid_size=grid_size)
    best = max((genetic, qaoa), key=lambda result: (result.objective, result.bitstring))
    exact = _optional_exact(problem)
    return QUBOSolution(
        method="hybrid-genetic+qaoa",
        bitstring=best.bitstring,
        selected_variables=best.selected_variables,
        objective=best.objective,
        evaluations=genetic.evaluations + qaoa.evaluations,
        generations=genetic.generations,
        qaoa_parameters=qaoa.qaoa_parameters,
        qaoa_expected_objective=qaoa.qaoa_expected_objective,
        qaoa_sampled_mean=qaoa.qaoa_sampled_mean,
        sample_counts=qaoa.sample_counts,
        exact_objective=exact[0] if exact else None,
        exact_bitstrings=exact[1] if exact else (),
    )


def solve_qubo(
    problem: QUBOProblem,
    *,
    method: Literal["genetic", "qaoa", "hybrid"] = "genetic",
    seed: int = 0,
    shots: int = 512,
    grid_size: int = 8,
    population_size: int = 96,
    generations: int = 160,
) -> QUBOSolution:
    """Solve one task-defined QUBO with the selected local search method."""
    if method == "genetic":
        return solve_genetic(problem, seed=seed, population_size=population_size, generations=generations)
    if method == "qaoa":
        return solve_qaoa(problem, seed=seed, shots=shots, grid_size=grid_size)
    if method == "hybrid":
        return solve_hybrid(
            problem,
            seed=seed,
            shots=shots,
            grid_size=grid_size,
            population_size=population_size,
            generations=generations,
        )
    raise ValueError("method must be one of: genetic, qaoa, hybrid")


def _optional_exact(problem: QUBOProblem) -> tuple[float, tuple[str, ...], int] | None:
    if len(problem.variables) > 16:
        return None
    return exact_solve(problem, max_variables=16)
