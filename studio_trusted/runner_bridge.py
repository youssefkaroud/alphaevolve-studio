"""Bridge between ``run_task.py`` and the trusted scoring pipeline.

The upstream runner's ``DockerEvaluator`` returns ``scores_to_maximize`` that
were computed *inside* the candidate's container. That channel is
candidate-controlled, which is why the ``trusted-scoring`` gate exists.

This module gives the runner a second, independent opinion:

1. take the candidate's ``program.py`` source,
2. compose it with the task's data-extraction runner (which emits solution data
   only, never a score),
3. run the composition in the isolation sandbox,
4. score the returned *data* with the task's controller-side scorer.

The result is a :class:`TrustedEvaluation` plus a comparison against whatever
the in-container evaluator claimed, so a divergence is visible in the run log
instead of silently trusted.
"""

from __future__ import annotations

import dataclasses
import importlib.util
import json
import sys
from pathlib import Path
from typing import Any, Mapping

from studio_isolation import IsolationPolicy
from studio_trusted.contract import ScorerProtocol
from studio_trusted.evaluate import TrustedEvaluation, evaluate_candidate

#: Layout expected inside a task directory for trusted scoring to be available.
TASK_SCORER_MODULE = "scorer.py"
TASK_RUNNER_MODULE = "candidate_runner.py"


class TrustedWiringError(RuntimeError):
    """The task is not set up for trusted scoring."""


@dataclasses.dataclass(frozen=True)
class TaskTrustedSetup:
    """The pieces a task needs to be scored by the controller."""

    task_dir: Path
    scorer: ScorerProtocol
    scorer_source: str
    runner_source: str

    def compose(self, candidate_source: str) -> str:
        """Build the single sandboxed program: runner + embedded candidate."""
        marker = 'if __name__ == "__main__":\n    raise SystemExit(main())'
        if marker not in self.runner_source:
            raise TrustedWiringError(
                f"{TASK_RUNNER_MODULE} does not expose the expected __main__ block"
            )
        replacement = (
            "if __name__ == \"__main__\":\n"
            "    import pathlib\n"
            f"    pathlib.Path('/work/candidate_program.py').write_text({candidate_source!r})\n"
            "    raise SystemExit(main(['/work/candidate_program.py']))\n"
        )
        return self.runner_source.replace(marker, replacement, 1)


def load_task_setup(task_dir: str | Path) -> TaskTrustedSetup:
    """Load a task's controller scorer and sandbox runner.

    Raises :class:`TrustedWiringError` with an actionable message when the task
    has not been migrated to the data contract, so the caller can fall back to
    the legacy path explicitly rather than by accident.
    """
    task_dir = Path(task_dir)
    scorer_path = task_dir / TASK_SCORER_MODULE
    runner_path = task_dir / TASK_RUNNER_MODULE
    missing = [path.name for path in (scorer_path, runner_path) if not path.is_file()]
    if missing:
        raise TrustedWiringError(
            f"task {task_dir.name!r} has no trusted scorer ({', '.join(missing)} missing); "
            "it can only be scored by the legacy in-container evaluator"
        )

    scorer = _import_scorer(scorer_path)
    if not isinstance(scorer, ScorerProtocol):
        raise TrustedWiringError(
            f"{scorer_path} must expose a scorer with name, primary_metric and score()"
        )
    return TaskTrustedSetup(
        task_dir=task_dir,
        scorer=scorer,
        scorer_source=scorer_path.read_text(encoding="utf-8"),
        runner_source=runner_path.read_text(encoding="utf-8"),
    )


def _import_scorer(path: Path) -> Any:
    """Import a task scorer module without leaving it on ``sys.path``."""
    module_name = f"studio_task_scorer_{path.parent.name}"
    spec = importlib.util.spec_from_file_location(module_name, path)
    if spec is None or spec.loader is None:
        raise TrustedWiringError(f"could not load scorer from {path}")
    module = importlib.util.module_from_spec(spec)
    previous = sys.modules.get(module_name)
    sys.modules[module_name] = module
    try:
        spec.loader.exec_module(module)
    finally:
        # Keep the module alive only through the object we captured.
        if previous is None:
            sys.modules.pop(module_name, None)
        else:
            sys.modules[module_name] = previous

    factory = getattr(module, "build_scorer", None)
    if callable(factory):
        scorer = factory()
        if scorer is None:
            raise TrustedWiringError(f"{path}.build_scorer() returned None")
        return scorer
    for attribute in ("SCORER", "scorer"):
        candidate = getattr(module, attribute, None)
        if candidate is not None:
            return candidate
    raise TrustedWiringError(
        f"{path} must expose build_scorer(), SCORER, or scorer"
    )


def score_candidate_source(
    candidate_source: str,
    *,
    task_name: str,
    task_sha256: str,
    setup: TaskTrustedSetup,
    policy: IsolationPolicy | None = None,
    seed: int | None = None,
    require_probe: bool = False,
) -> TrustedEvaluation:
    """Run the task's data extraction in the sandbox and score the result.

    ``require_probe`` asks the sandbox to prove its boundary with a live
    hostile probe before the candidate runs. The preflight leaves it off; the
    per-candidate divergence guard turns it on.
    """
    composed = setup.compose(candidate_source)
    return evaluate_candidate(
        composed,
        task_name=task_name,
        task_sha256=task_sha256,
        scorer=setup.scorer,
        scorer_source=setup.scorer_source,
        policy=policy,
        seed=seed,
        require_probe=require_probe,
    )


def compare_with_in_container(
    trusted: TrustedEvaluation,
    in_container_scores: Mapping[str, Any] | None,
) -> dict:
    """Report how the controller score relates to the container's claim.

    This never *reconciles* the two — the controller score is authoritative and
    the in-container number is recorded only as a diagnostic. A large divergence
    is exactly the signature of a candidate that manipulated its own evaluator.
    """
    from studio_trusted.evaluate import TrustedEvaluationError

    report: dict[str, Any] = {
        "controllerScore": trusted.primary_value,
        "controllerMetric": trusted.primary_metric,
        "controllerFeasible": trusted.feasible,
        "controllerFailure": trusted.failure,
        "inContainerScores": dict(in_container_scores or {}),
        "divergence": None,
        "suspicious": False,
    }
    claimed = None
    if in_container_scores:
        raw = in_container_scores.get(trusted.primary_metric)
        if raw is None and len(in_container_scores) == 1:
            raw = next(iter(in_container_scores.values()))
        try:
            claimed = float(raw) if raw is not None else None
        except (TypeError, ValueError):
            claimed = None
    if claimed is not None and trusted.primary_value is not None:
        divergence = abs(claimed - trusted.primary_value)
        report["divergence"] = divergence
        # A claim materially above the recomputed score is the forgery signature.
        report["suspicious"] = claimed > trusted.primary_value + max(
            0.05, 0.10 * abs(trusted.primary_value)
        )
    elif claimed is not None and trusted.primary_value is None:
        report["suspicious"] = claimed > 0
    return report


def summarise(trusted: TrustedEvaluation, comparison: Mapping[str, Any]) -> str:
    """One-line human summary for the run log."""
    parts = [
        f"controller {trusted.primary_metric}="
        + ("n/a" if trusted.primary_value is None else f"{trusted.primary_value:.4f}"),
        f"feasible={trusted.feasible}",
    ]
    if comparison.get("inContainerScores"):
        claimed = comparison["inContainerScores"].get(trusted.primary_metric)
        if claimed is not None:
            parts.append(f"in-container={claimed}")
    if comparison.get("suspicious"):
        parts.append("DIVERGENCE: in-container score exceeds the controller score")
    if trusted.failure:
        parts.append(f"failure={trusted.failure}")
    return "; ".join(parts)
