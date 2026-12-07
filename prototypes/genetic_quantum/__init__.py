"""No-spend prototypes for neuroevolution and quantum-classical interfaces.

Nothing in this package calls an LLM provider, a network service, or quantum
hardware. The statevector backend is a classical local simulator.
"""

from .neuroevolution import EvolutionConfig, EvolutionResult, run_evolution
from .quantum import (
    ExactMaxCutResult,
    HardwareAuthorizationRequired,
    MaxCutGraph,
    QAOAEvaluation,
    QAOAGridSearchResult,
    QAOAParameters,
    StatevectorSimulator,
    cut_value,
    evaluate_qaoa,
    exact_max_cut,
    grid_search_qaoa_p1,
)

__all__ = [
    "EvolutionConfig",
    "EvolutionResult",
    "ExactMaxCutResult",
    "HardwareAuthorizationRequired",
    "MaxCutGraph",
    "QAOAEvaluation",
    "QAOAGridSearchResult",
    "QAOAParameters",
    "StatevectorSimulator",
    "cut_value",
    "evaluate_qaoa",
    "exact_max_cut",
    "grid_search_qaoa_p1",
    "run_evolution",
]
