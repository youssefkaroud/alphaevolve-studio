"""A provider-neutral QAOA interface plus a tiny local statevector simulator.

The simulator computes a quantum circuit's state vector on a classical CPU. It
is not quantum hardware and offers no evidence of quantum advantage. No remote
provider adapter is included in this prototype.
"""

from __future__ import annotations

import bisect
import cmath
import math
import random
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal, Protocol

BackendKind = Literal["simulator", "hardware"]


@dataclass(frozen=True)
class MaxCutGraph:
    """Simple, unweighted, undirected Max-Cut instance."""

    num_nodes: int
    edges: tuple[tuple[int, int], ...]

    def __post_init__(self) -> None:
        if isinstance(self.num_nodes, bool) or not isinstance(self.num_nodes, int) or self.num_nodes < 1:
            raise ValueError("num_nodes must be a positive integer")
        normalized: list[tuple[int, int]] = []
        for edge in self.edges:
            if len(edge) != 2:
                raise ValueError("each edge must contain exactly two node indices")
            left, right = edge
            if any(isinstance(node, bool) or not isinstance(node, int) for node in edge):
                raise ValueError("edge endpoints must be integers")
            if not 0 <= left < self.num_nodes or not 0 <= right < self.num_nodes:
                raise ValueError("edge endpoint is outside the graph")
            if left == right:
                raise ValueError("self-loops are not supported")
            canonical = (min(left, right), max(left, right))
            if canonical in normalized:
                raise ValueError(f"duplicate undirected edge: {canonical}")
            normalized.append(canonical)
        object.__setattr__(self, "edges", tuple(sorted(normalized)))


def cut_value(bitstring: str, graph: MaxCutGraph) -> int:
    """Compute the exact classical cut value for one measured bitstring."""
    if len(bitstring) != graph.num_nodes or any(bit not in "01" for bit in bitstring):
        raise ValueError("bitstring must contain one 0/1 bit per graph node")
    return sum(bitstring[left] != bitstring[right] for left, right in graph.edges)


@dataclass(frozen=True)
class ExactMaxCutResult:
    """Exact classical baseline, enumerating one representative per complement pair."""

    optimal_value: int
    optimal_bitstrings: tuple[str, ...]
    assignments_evaluated: int


def exact_max_cut(graph: MaxCutGraph) -> ExactMaxCutResult:
    """Solve a tiny Max-Cut instance by bounded exhaustive classical search.

    Fixing node zero to ``0`` removes complement-equivalent bitstrings. The
    explicit 20-node cap prevents accidental exponential work on larger inputs.
    This is a classical reference baseline, not a quantum result.
    """
    max_nodes = 20
    if graph.num_nodes > max_nodes:
        raise ValueError(f"exact Max-Cut baseline supports at most {max_nodes} nodes")

    suffix_width = graph.num_nodes - 1
    assignment_count = 1 << suffix_width
    best_value = -1
    best_bitstrings: list[str] = []
    for suffix in range(assignment_count):
        tail = format(suffix, f"0{suffix_width}b") if suffix_width else ""
        bitstring = "0" + tail
        value = cut_value(bitstring, graph)
        if value > best_value:
            best_value = value
            best_bitstrings = [bitstring]
        elif value == best_value:
            best_bitstrings.append(bitstring)
    return ExactMaxCutResult(
        optimal_value=best_value,
        optimal_bitstrings=tuple(best_bitstrings),
        assignments_evaluated=assignment_count,
    )


@dataclass(frozen=True)
class QAOAParameters:
    """The p-layer angle vectors (gamma_0..gamma_p-1, beta_0..beta_p-1)."""

    gammas: tuple[float, ...]
    betas: tuple[float, ...]

    def __post_init__(self) -> None:
        if not self.gammas or len(self.gammas) != len(self.betas):
            raise ValueError("QAOA needs equally sized, non-empty gamma and beta vectors")
        if any(not math.isfinite(value) for value in (*self.gammas, *self.betas)):
            raise ValueError("QAOA angles must be finite")


@dataclass(frozen=True)
class QAOAEvaluation:
    """Measured samples and optional exact expectation from a simulator."""

    backend_name: str
    backend_kind: BackendKind
    shots: int
    counts: Mapping[str, int]
    sampled_mean_cut: float
    exact_mean_cut: float | None = None
    job_id: str | None = None

    def __post_init__(self) -> None:
        if not self.backend_name:
            raise ValueError("backend_name must not be empty")
        if self.backend_kind not in ("simulator", "hardware"):
            raise ValueError("backend_kind must be simulator or hardware")
        if self.shots < 1:
            raise ValueError("shots must be positive")
        if not math.isfinite(self.sampled_mean_cut):
            raise ValueError("sampled_mean_cut must be finite")
        if self.exact_mean_cut is not None and not math.isfinite(self.exact_mean_cut):
            raise ValueError("exact_mean_cut must be finite when provided")
        if self.backend_kind == "hardware" and not self.job_id:
            raise ValueError("hardware results must include a provider job identifier")


@dataclass(frozen=True)
class QAOAGridSearchResult:
    """Best p=1 parameters found by a finite local statevector grid sweep."""

    parameters: QAOAParameters
    exact_mean_cut: float
    grid_size: int
    evaluations: int


class QAOABackend(Protocol):
    """Adapter contract. A real provider adapter must be separate and opt-in."""

    kind: BackendKind
    backend_name: str

    def evaluate(
        self,
        graph: MaxCutGraph,
        parameters: QAOAParameters,
        *,
        shots: int,
        seed: int,
    ) -> QAOAEvaluation:
        """Execute or simulate the circuit and return raw samples plus metadata."""
        ...


class HardwareAuthorizationRequired(PermissionError):
    """Raised before a hardware backend can be invoked without an explicit flag."""


def evaluate_qaoa(
    backend: QAOABackend,
    graph: MaxCutGraph,
    parameters: QAOAParameters,
    *,
    shots: int = 1024,
    seed: int = 0,
    hardware_authorized: bool = False,
) -> QAOAEvaluation:
    """Invoke a backend only after policy checks; validate its returned samples.

    ``hardware_authorized`` is only a local safety hook. In an application it
    must be supplied by a separate per-run operator-consent and budget policy;
    it is not a provider credential or a guarantee that a run is cost-free.
    """
    if isinstance(shots, bool) or not isinstance(shots, int) or shots < 1:
        raise ValueError("shots must be a positive integer")
    if isinstance(seed, bool) or not isinstance(seed, int):
        raise ValueError("seed must be an integer")
    if backend.kind == "hardware" and not hardware_authorized:
        raise HardwareAuthorizationRequired(
            "hardware execution is disabled; require separate explicit QPU consent"
        )

    result = backend.evaluate(graph, parameters, shots=shots, seed=seed)
    if result.backend_kind != backend.kind or result.backend_name != backend.backend_name:
        raise ValueError("backend result identity does not match the selected adapter")
    if result.shots != shots or sum(result.counts.values()) != shots:
        raise ValueError("backend result shot count does not match the request")
    if not result.counts:
        raise ValueError("backend returned no measured outcomes")
    for bitstring, count in result.counts.items():
        if isinstance(count, bool) or not isinstance(count, int) or count < 0:
            raise ValueError("measurement counts must be non-negative integers")
        cut_value(bitstring, graph)
    measured_mean = sum(
        count * cut_value(bitstring, graph)
        for bitstring, count in result.counts.items()
    ) / shots
    if not math.isclose(measured_mean, result.sampled_mean_cut, rel_tol=1e-9, abs_tol=1e-9):
        raise ValueError("sampled_mean_cut is inconsistent with returned counts")
    return result


class StatevectorSimulator:
    """Exact statevector QAOA simulation for small Max-Cut graphs (classical CPU)."""

    kind: BackendKind = "simulator"
    backend_name = "local-statevector"
    max_nodes = 12

    def evaluate(
        self,
        graph: MaxCutGraph,
        parameters: QAOAParameters,
        *,
        shots: int,
        seed: int,
    ) -> QAOAEvaluation:
        if graph.num_nodes > self.max_nodes:
            raise ValueError(f"local statevector simulator supports at most {self.max_nodes} nodes")
        if isinstance(shots, bool) or not isinstance(shots, int) or shots < 1:
            raise ValueError("shots must be a positive integer")
        if isinstance(seed, bool) or not isinstance(seed, int):
            raise ValueError("seed must be an integer")

        dimension = 1 << graph.num_nodes
        amplitude = 1.0 / math.sqrt(dimension)
        state = [complex(amplitude, 0.0) for _ in range(dimension)]
        bitstrings = [format(index, f"0{graph.num_nodes}b") for index in range(dimension)]
        costs = [cut_value(bits, graph) for bits in bitstrings]

        for gamma, beta in zip(parameters.gammas, parameters.betas):
            # Cost phase: U_C(gamma)|z> = exp(-i * gamma * C(z))|z>.
            for index, cost in enumerate(costs):
                state[index] *= cmath.exp(-1j * gamma * cost)
            # Mixer: U_B(beta) = product_j exp(-i * beta * X_j).
            cos_beta = math.cos(beta)
            minus_i_sin_beta = -1j * math.sin(beta)
            for qubit_index in range(graph.num_nodes):
                mask = 1 << (graph.num_nodes - 1 - qubit_index)
                for index in range(dimension):
                    if index & mask:
                        continue
                    partner = index | mask
                    zero_amplitude = state[index]
                    one_amplitude = state[partner]
                    state[index] = cos_beta * zero_amplitude + minus_i_sin_beta * one_amplitude
                    state[partner] = minus_i_sin_beta * zero_amplitude + cos_beta * one_amplitude

        probabilities = [value.real * value.real + value.imag * value.imag for value in state]
        total_probability = sum(probabilities)
        if not math.isfinite(total_probability) or total_probability <= 0.0:
            raise ArithmeticError("statevector has invalid total probability")
        probabilities = [probability / total_probability for probability in probabilities]
        exact_mean = sum(probability * cost for probability, cost in zip(probabilities, costs))

        cumulative: list[float] = []
        running = 0.0
        for probability in probabilities:
            running += probability
            cumulative.append(running)
        cumulative[-1] = 1.0  # absorb harmless floating-point drift

        rng = random.Random(seed)
        counts: dict[str, int] = {}
        for _ in range(shots):
            index = bisect.bisect_left(cumulative, rng.random())
            bitstring = bitstrings[min(index, dimension - 1)]
            counts[bitstring] = counts.get(bitstring, 0) + 1
        sampled_mean = sum(
            count * costs[index]
            for index, bits in enumerate(bitstrings)
            if (count := counts.get(bits, 0))
        ) / shots
        return QAOAEvaluation(
            backend_name=self.backend_name,
            backend_kind=self.kind,
            shots=shots,
            counts=counts,
            sampled_mean_cut=sampled_mean,
            exact_mean_cut=exact_mean,
        )


def grid_search_qaoa_p1(
    graph: MaxCutGraph, *, grid_size: int = 16
) -> QAOAGridSearchResult:
    """Find the best p=1 angles on a finite local classical-simulation grid.

    The sweep searches ``gamma`` in [0, 2π) and ``beta`` in [0, π), scoring
    each point with the simulator's exact expectation rather than a noisy
    sampled estimate. It is intentionally bounded to graphs of at most eight
    nodes and grids of at most 64 points per angle. It neither submits a QPU
    job nor claims an advantage over classical optimization.
    """
    if isinstance(grid_size, bool) or not isinstance(grid_size, int) or not 2 <= grid_size <= 64:
        raise ValueError("grid_size must be an integer between 2 and 64")
    if graph.num_nodes > 8:
        raise ValueError("p=1 grid search supports at most 8 nodes")

    simulator = StatevectorSimulator()
    best_score = -math.inf
    best_parameters: QAOAParameters | None = None
    evaluations = 0
    for gamma_index in range(grid_size):
        gamma = 2.0 * math.pi * gamma_index / grid_size
        for beta_index in range(grid_size):
            beta = math.pi * beta_index / grid_size
            parameters = QAOAParameters(gammas=(gamma,), betas=(beta,))
            result = simulator.evaluate(graph, parameters, shots=1, seed=0)
            if result.exact_mean_cut is None:
                raise ArithmeticError("local statevector simulator omitted its exact expectation")
            evaluations += 1
            if result.exact_mean_cut > best_score + 1e-12:
                best_score = result.exact_mean_cut
                best_parameters = parameters

    if best_parameters is None:
        raise ArithmeticError("p=1 grid search did not evaluate any parameter points")
    return QAOAGridSearchResult(
        parameters=best_parameters,
        exact_mean_cut=best_score,
        grid_size=grid_size,
        evaluations=evaluations,
    )
