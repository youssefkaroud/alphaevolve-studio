"""The candidate data contract: what a candidate may return, and what is rejected.

A candidate emits one JSON object on stdout. The only permitted shape is a
``studio.solution/v1`` envelope carrying a solution payload:

.. code-block:: json

    {"schema": "studio.solution/v1",
     "solution": {"selected": [0, 2, 4, 6]},
     "notes": "optional free text"}

Rules, all enforced here and nowhere else:

* exactly one JSON object, no surrounding prose or extra output lines
* ``schema`` must be exactly ``studio.solution/v1``
* ``solution`` must be a JSON object whose values are arrays/numbers/strings/bools
* unknown top-level keys are rejected (forward compatibility is explicit)
* numbers must be finite; ``NaN``/``Infinity``/huge exponents are rejected
* the raw payload is size-capped before parsing

There is deliberately **no** field anywhere in this contract named ``score``,
``scores``, ``fitness``, ``objective_value`` or similar. If a candidate emits one,
it is an unknown field and the run fails closed — a candidate cannot even attempt
to supply a score through this channel.
"""

from __future__ import annotations

import dataclasses
import json
import math
from collections.abc import Mapping
from typing import Any, Protocol, runtime_checkable

SOLUTION_SCHEMA = "studio.solution/v1"
ALLOWED_TOP_LEVEL = frozenset({"schema", "solution", "notes"})
MAX_SOLUTION_BYTES = 512 * 1024
MAX_SOLUTION_KEYS = 64
MAX_NOTES_CHARS = 2000

#: Field names that would indicate a candidate trying to supply its own score.
FORBIDDEN_SCORE_FIELDS = frozenset(
    {
        "score",
        "scores",
        "scores_to_maximize",
        "fitness",
        "objective_value",
        "metric",
        "metrics",
        "reward",
        "ranking_score",
        "result_score",
    }
)


class CandidateDataError(ValueError):
    """Candidate output violated the data contract. Always fails closed."""


@dataclasses.dataclass(frozen=True)
class SolutionEnvelope:
    """A parsed, validated candidate solution payload."""

    solution: Mapping[str, Any]
    notes: str
    raw_sha256: str

    def to_dict(self) -> dict:
        return {
            "solution": dict(self.solution),
            "notes": self.notes,
            "rawSha256": self.raw_sha256,
        }


@dataclasses.dataclass(frozen=True)
class ScoredCandidate:
    """A candidate solution plus the trusted score computed *about* it."""

    metrics: Mapping[str, float]
    primary_metric: str
    feasible: bool
    violations: tuple[str, ...]
    provenance: Mapping[str, str]

    def to_dict(self) -> dict:
        return {
            "metrics": {key: float(value) for key, value in self.metrics.items()},
            "primaryMetric": self.primary_metric,
            "feasible": self.feasible,
            "violations": list(self.violations),
            "provenance": dict(self.provenance),
        }


@runtime_checkable
class ScorerProtocol(Protocol):
    """A task-owned scorer. Runs in the controller, never in the sandbox."""

    @property
    def name(self) -> str: ...

    @property
    def primary_metric(self) -> str: ...

    def score(self, solution: Mapping[str, Any]) -> tuple[Mapping[str, float], tuple[str, ...]]:
        """Return ``(metrics, constraint_violations)`` computed from ``solution``.

        Implementations must validate every field of ``solution`` themselves and
        must never read a score from it. Raising :class:`CandidateDataError` is
        treated as infeasible-with-reason rather than a crash.
        """
        ...


def parse_solution(stdout: str, *, max_bytes: int = MAX_SOLUTION_BYTES) -> SolutionEnvelope:
    """Parse candidate stdout into a validated envelope, or fail closed.

    The parser is strict on purpose: tolerant parsing is how in-band score
    injection sneaks back in.
    """
    import hashlib

    if not isinstance(stdout, str):
        raise CandidateDataError("candidate output must be text")
    raw = stdout.encode("utf-8", "replace")
    if len(raw) > max_bytes:
        raise CandidateDataError(f"candidate output exceeds {max_bytes} bytes")
    if not stdout.strip():
        raise CandidateDataError("candidate produced no output")

    try:
        payload = json.loads(stdout, parse_constant=_reject_constant)
    except json.JSONDecodeError as error:
        raise CandidateDataError(f"candidate output is not valid JSON: {error.msg}") from error
    except CandidateDataError:
        raise
    except (ValueError, RecursionError) as error:
        raise CandidateDataError(f"candidate output could not be parsed: {error}") from error

    if not isinstance(payload, dict):
        raise CandidateDataError("candidate output must be a single JSON object")

    unknown = sorted(set(payload) - ALLOWED_TOP_LEVEL)
    if unknown:
        if FORBIDDEN_SCORE_FIELDS & set(unknown):
            raise CandidateDataError(
                "candidate attempted to supply a score; only solution data is accepted "
                f"(rejected: {', '.join(sorted(FORBIDDEN_SCORE_FIELDS & set(unknown)))})"
            )
        raise CandidateDataError(f"unknown field(s) in candidate output: {', '.join(unknown)}")

    schema = payload.get("schema")
    if schema != SOLUTION_SCHEMA:
        raise CandidateDataError(f"schema must be {SOLUTION_SCHEMA!r}")

    solution = payload.get("solution")
    if not isinstance(solution, dict):
        raise CandidateDataError("solution must be a JSON object")
    if not solution:
        raise CandidateDataError("solution must not be empty")
    if len(solution) > MAX_SOLUTION_KEYS:
        raise CandidateDataError(f"solution has more than {MAX_SOLUTION_KEYS} keys")

    for key, value in solution.items():
        _validate_solution_value(key, value)

    notes = payload.get("notes", "")
    if not isinstance(notes, str):
        raise CandidateDataError("notes must be a string")
    if len(notes) > MAX_NOTES_CHARS:
        raise CandidateDataError(f"notes exceeds {MAX_NOTES_CHARS} characters")

    return SolutionEnvelope(
        solution=solution,
        notes=notes,
        raw_sha256=hashlib.sha256(raw).hexdigest(),
    )


def _validate_solution_value(key: str, value: Any) -> None:
    if isinstance(value, bool):
        return
    if isinstance(value, (int, float)):
        if not math.isfinite(float(value)):
            raise CandidateDataError(f"solution[{key!r}] is not finite")
        return
    if isinstance(value, str):
        if len(value) > MAX_NOTES_CHARS:
            raise CandidateDataError(f"solution[{key!r}] string is too long")
        return
    if isinstance(value, list):
        if len(value) > 100_000:
            raise CandidateDataError(f"solution[{key!r}] array is too long")
        for item in value:
            if isinstance(item, bool):
                continue
            if isinstance(item, int):
                continue
            if isinstance(item, float):
                if not math.isfinite(item):
                    raise CandidateDataError(f"solution[{key!r}] contains a non-finite number")
                continue
            if isinstance(item, str):
                if len(item) > MAX_NOTES_CHARS:
                    raise CandidateDataError(f"solution[{key!r}] contains an over-long string")
                continue
            raise CandidateDataError(
                f"solution[{key!r}] contains {type(item).__name__}; "
                "arrays may hold only numbers, booleans, or strings"
            )
        return
    raise CandidateDataError(
        f"solution[{key!r}] is {type(value).__name__}; "
        "only numbers, booleans, strings, and arrays of those are allowed"
    )


def _reject_constant(name: str) -> Any:
    raise CandidateDataError(f"candidate output contains non-finite JSON constant {name!r}")
