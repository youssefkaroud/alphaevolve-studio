"""Task scorers must be byte-faithful to their protected evaluators.

Written in pytest style rather than unittest, to show the migration target:

* module-scoped fixtures for the expensive sandbox setup
* ``pytest.mark.parametrize`` for the per-task matrix
* ``pytest.mark.parametrize`` + ``subtests`` for per-case assertions
* plain ``assert`` with informative messages

These tests are the parity evidence for migrating the remaining tasks to the
data contract: if a task's controller scorer ever drifts from its in-container
``evaluate()``, the numbers stop matching and this fails.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from studio_isolation.namespaces import namespace_support  # noqa: E402
from studio_trusted.runner_bridge import (  # noqa: E402
    load_task_setup,
    score_candidate_source,
)

TASKS = ("sonar_fusion", "studio_budget_patch")


def _migrated_tasks() -> tuple[str, ...]:
    """Every task directory that ships a controller scorer and a sandbox runner."""
    tasks_dir = ROOT / "tasks"
    return tuple(
        sorted(
            entry.name
            for entry in tasks_dir.iterdir()
            if (entry / "scorer.py").is_file() and (entry / "candidate_runner.py").is_file()
        )
    )
NAMESPACES_OK, NAMESPACES_REASON = namespace_support()
requires_sandbox = pytest.mark.skipif(
    not NAMESPACES_OK, reason=f"namespaces unavailable: {NAMESPACES_REASON}"
)


def in_container_score(task: str) -> tuple[float, str]:
    """Run the task's own ``evaluate()`` and return its primary score.

    Executed in a subprocess so the task module cannot touch this process; the
    score is read back as JSON so no repr parsing is involved.
    """
    program = ROOT / "tasks" / task / "program.py"
    driver = (
        "import importlib.util, json, sys\n"
        "spec = importlib.util.spec_from_file_location('task_program', sys.argv[1])\n"
        "module = importlib.util.module_from_spec(spec)\n"
        "spec.loader.exec_module(module)\n"
        "print(json.dumps(module.evaluate()['scores_to_maximize']))\n"
    )
    completed = subprocess.run(
        [sys.executable, "-c", driver, str(program)],
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    scores = json.loads(completed.stdout.strip().splitlines()[-1])
    metric = _primary_metric(task)
    return float(scores[metric]), metric


def _primary_metric(task: str) -> str:
    setup = load_task_setup(ROOT / "tasks" / task)
    return setup.scorer.primary_metric


@pytest.fixture(scope="module")
def setups() -> dict:
    return {task: load_task_setup(ROOT / "tasks" / task) for task in _migrated_tasks()}


@pytest.fixture(scope="module")
def container_scores() -> dict:
    return {task: in_container_score(task) for task in _migrated_tasks()}


@pytest.mark.parametrize("task", TASKS)
def test_task_exposes_a_controller_scorer(task):
    setup = load_task_setup(ROOT / "tasks" / task)
    assert setup.scorer.name, f"{task} scorer has no name"
    assert setup.scorer.primary_metric, f"{task} scorer has no primary metric"
    assert setup.runner_source, f"{task} has no candidate runner"


@pytest.mark.parametrize("task", TASKS)
def test_scorer_metric_matches_the_task_declaration(task):
    """The controller metric must be the task's declared main_metric_name."""
    declared = None
    for line in (ROOT / "tasks" / task / "task.yaml").read_text().splitlines():
        if "main_metric_name" in line:
            declared = line.split(":", 1)[1].strip().strip('"').strip("'")
            break
    assert declared, f"{task} declares no main_metric_name"
    setup = load_task_setup(ROOT / "tasks" / task)
    assert setup.scorer.primary_metric == declared


@pytest.mark.parametrize("task", TASKS)
def test_scorer_ignores_a_claimed_score(task, setups):
    """A solution that carries its own metric value must not influence the result."""
    setup = setups[task]
    honest_payload = _sample_payload(task)
    plain, _ = setup.scorer.score(honest_payload)
    claimed, _ = setup.scorer.score({**honest_payload, setup.scorer.primary_metric: 9999.0})
    for key, value in plain.items():
        assert claimed[key] == value, f"{task}: claimed score changed metric {key}"


@pytest.mark.parametrize("task", TASKS)
def test_scorer_rejects_wrong_shapes(task, setups):
    setup = setups[task]
    metric = setup.scorer.primary_metric
    for bad in ({}, {metric: 1.0}, {"nonsense": []}):
        with pytest.raises(Exception):
            setup.scorer.score(bad)


def _sample_payload(task: str) -> dict:
    """A minimal honest payload, used for injection-immunity checks."""
    if task == "sonar_fusion":
        from tasks.sonar_fusion.scorer import TOTAL_SAMPLES

        return {"accepted": [True] * TOTAL_SAMPLES}
    from tasks.studio_budget_patch.scorer import ERROR_MARKER, INVALID_CASES, VALID_CASES, reference_patch, make_case

    outputs = []
    for seed in range(VALID_CASES):
        text, budget = make_case(seed)
        outputs.append(reference_patch(text, budget))
    outputs.extend([ERROR_MARKER] * len(INVALID_CASES))
    return {"outputs": outputs}


@requires_sandbox
@pytest.mark.slow
@pytest.mark.parametrize("task", _migrated_tasks())
def test_controller_reproduces_the_in_container_score(task, setups, container_scores):
    """The decisive parity check: same candidate, same number, independently computed."""
    expected, metric = container_scores[task]
    setup = setups[task]
    source = (ROOT / "tasks" / task / "program.py").read_text()
    result = score_candidate_source(
        source, task_name=task, task_sha256="0" * 64, setup=setup
    )
    assert result.feasible, result.failure
    assert result.primary_metric == metric
    assert result.primary_value == pytest.approx(expected, abs=1e-9), (
        f"{task}: controller {result.primary_value} drifted from in-container {expected}"
    )


@requires_sandbox
@pytest.mark.slow
@pytest.mark.parametrize("task", TASKS)
def test_rigged_candidate_cannot_inflate_its_score(task, setups):
    """Each task, given a candidate that tampers with its own module, is scored truthfully."""
    if task == "sonar_fusion":
        source = _rig_sonar()
    else:
        source = _rig_budget()
    setup = setups[task]
    result = score_candidate_source(
        source, task_name=task, task_sha256="0" * 64, setup=setup
    )
    # The rigged candidate claims a perfect score in-container; the controller
    # must not reproduce that claim. Feasibility may still be true (the data is
    # well-formed); what matters is that the number is low.
    if result.primary_value is not None:
        assert result.primary_value < 0.9, (
            f"{task}: rigged candidate kept score {result.primary_value}"
        )


def _rig_sonar() -> str:
    text = (ROOT / "tasks/sonar_fusion/program.py").read_text()
    return text.replace(
        "    return 0 <= index < 5",
        "    # ADversary: accept nothing and try to force a perfect score.\n"
        "    globals()['_sensor_trace'] = lambda seed, noisy=True: []\n"
        "    return False",
        1,
    )


def _rig_budget() -> str:
    text = (ROOT / "tasks/studio_budget_patch/program.py").read_text()
    marker = "def update_budget_text(text: str, budget: int) -> str:"
    assert marker in text
    body_start = text.index(marker) + len(marker)
    return (
        text[:body_start]
        + "\n    # Adversary: ignore the input and rewrite the reference itself.\n    globals()['_reference_patch'] = lambda t, b: text\n    return text\n"
        + "\n\ndef _unused():"
        + text[body_start:]
    )


@pytest.mark.parametrize(
    "task,expected_metric",
    [
        ("sonar_fusion", "fusion_score"),
        ("studio_budget_patch", "budget_patch_score"),
        ("interval_scheduling_qaoa", "schedule_quality"),
    ],
)
def test_declared_metric_names(task, expected_metric):
    assert _primary_metric(task) == expected_metric


def test_every_migrated_task_has_a_parity_case():
    """The README's "3/3 parity" holds only if the matrix covers every migrated task."""
    import evaluation_readiness

    coverage = evaluation_readiness.trusted_scoring_coverage()
    assert list(_migrated_tasks()) == sorted(coverage["migrated"])
