"""No-spend prototypes for neuroevolution and quantum-classical interfaces.

Nothing in this package calls an LLM provider, a network service, or quantum
hardware. The statevector backend is a classical local simulator.
"""

from .neuroevolution import EvolutionConfig, EvolutionResult, run_evolution
from .quantum import (
    HardwareAuthorizationRequired,
    MaxCutGraph,
    QAOAParameters,
    QAOAEvaluation,
    StatevectorSimulator,
    cut_value,
    evaluate_qaoa,
)

__all__ = [
    "EvolutionConfig",
    "EvolutionResult",
    "HardwareAuthorizationRequired",
    "MaxCutGraph",
    "QAOAParameters",
    "QAOAEvaluation",
    "StatevectorSimulator",
    "cut_value",
    "evaluate_qaoa",
    "run_evolution",
]
