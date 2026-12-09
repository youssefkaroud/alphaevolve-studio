"""Trusted scoring: candidate output is data, never a score.

The defect this package exists to fix is narrow and specific: upstream's
``evaluate() -> scores_to_maximize`` contract lets candidate code *state* its own
score, and any in-band parser (stdout delimiters, JSON keys, exit codes) is
therefore candidate-controlled. Changing the delimiter rules cannot fix that,
because the candidate controls everything on its side of the boundary.

The replacement contract:

1. Candidate code returns **structured data** describing a solution — never a score.
2. The data crosses the boundary as untrusted text, is size-capped, and is parsed
   by a strict parser that rejects malformed, extra, non-finite, or unknown fields.
3. A :class:`TrustedScorer` owned by the task — running in the *controller*
   process, not in the sandbox — validates the data against task constraints and
   **recomputes** every metric from the task instance.
4. The score is bound to hashes of candidate source, scorer source, task, seed,
   and policy, so it cannot be transplanted between runs.

Nothing in this package trusts a number that came out of the sandbox.
"""

from __future__ import annotations

from .contract import (
    CandidateDataError,
    ScoredCandidate,
    ScorerProtocol,
    SolutionEnvelope,
    parse_solution,
)
from .evaluate import TrustedEvaluation, evaluate_candidate

__all__ = [
    "CandidateDataError",
    "ScoredCandidate",
    "ScorerProtocol",
    "SolutionEnvelope",
    "TrustedEvaluation",
    "evaluate_candidate",
    "parse_solution",
]
