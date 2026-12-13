"""Task scorers must be byte-faithful to their protected evaluators.

Written in pytest style rather than unittest, to show the migration target:

* module-scoped fixtures for the expensive sandbox setup
* ``pytest.mark.parametrize`` for the per-task matrix
* ``pytest.mark.parametrize`` + ``subtests`` for per-case assertions
* plain ``assert`` with informative messages

These tests are the parity evidence for migrating the remaining tasks to the
data contract. The number the candidate's own ``evaluate()`` reports is a claim:
it is produced here by running the evaluator's script inside the isolation
sandbox, with the boundary proved by a live hostile probe, and parsed with the
same single-separator rule the runner installs. The controller score is computed
independently from the candidate's solution data. The two are then compared with
the same function the run path uses, so a drift or a forgery fails here.
"""

from __future__ import annotations

import importlib
import json
import os
import shutil
import sys
import textwrap
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import run_task  # noqa: E402
from studio_isolation import IsolationPolicy, run_isolated  # noqa: E402
from studio_isolation.namespaces import namespace_support  # noqa: E402
from studio_trusted.divergence import (  # noqa: E402
    GuardConfig,
    install_guard,
    parse_memory_limit,
    read_report,
)
from studio_trusted.runner_bridge import (  # noqa: E402
    compare_with_in_container,
    load_task_setup,
    score_candidate_source,
)

TASKS = ("sonar_fusion", "studio_budget_patch")

#: The delimiter upstream's evaluator prints before the JSON result.
RESULT_SEPARATOR = "~~~~~~~RESULT_SEPARATOR~~~~~~~"

CLAIM_POLICY = IsolationPolicy(wall_seconds=60, cpu_seconds=40)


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
requires_sandbox = pytest.mark.skipif(not NAMESPACES_OK, reason=f"namespaces unavailable: {NAMESPACES_REASON}")


def evaluator_script(code: str, parent_output=None) -> str:
    """The script upstream's ``DockerEvaluator`` runs in the container.

    Same text as ``DockerEvaluator._build_script`` at upstream snapshot
    ``c426949`` (Google LLC, Apache-2.0; see ``THIRD_PARTY_NOTICES.md``), so the
    claim parsed here is the claim the container would produce.
    """
    try:
        parent_output_json = json.dumps(parent_output)
    except (TypeError, ValueError):
        parent_output_json = "null"
    return textwrap.dedent("""
        import json

        try:
            raw_input = {parent_output_json}
            PARENT_OUTPUT = json.loads(raw_input)
        except Exception:
            PARENT_OUTPUT = None

        {code}

        if 'evaluate' not in dir():
            raise ValueError('Function "evaluate" not found.')

        result = evaluate()
        print("{result_separator}")
        print(json.dumps(result))
    """).format(
        code=code,
        result_separator=RESULT_SEPARATOR,
        parent_output_json=repr(parent_output_json),
    )


def parse_claim(output: str) -> dict:
    """Studio's hardened parser: exactly one separator, then JSON."""
    parts = output.split(RESULT_SEPARATOR)
    if len(parts) != 2:
        raise AssertionError(f"expected exactly one result separator; found {len(parts) - 1}")
    return json.loads(parts[1].strip())


def sandboxed_claim(source: str, *, policy: IsolationPolicy | None = None):
    """Run the candidate's ``evaluate()`` in the sandbox and return its claim.

    The boundary is proved with a live hostile probe before the candidate runs,
    and the result must report a verified boundary and a clean exit.
    """
    result = run_isolated(evaluator_script(source), policy or CLAIM_POLICY, require_probe=True)
    assert result.verified, f"sandbox boundary not verified: {result.findings}"
    assert result.outcome.returncode == 0, result.outcome.stderr
    return parse_claim(result.outcome.stdout), result


#: Set ALPHAEVOLVE_REPO to an upstream checkout to run the guard against the
#: real evaluator class. The offline suite has no checkout and skips it.
UPSTREAM_REPO = os.environ.get("ALPHAEVOLVE_REPO")
requires_upstream = pytest.mark.skipif(
    not UPSTREAM_REPO or not (Path(UPSTREAM_REPO) / "src" / "components" / "evaluator_client.py").is_file(),
    reason="set ALPHAEVOLVE_REPO to an upstream AlphaEvolve checkout",
)


def _primary_metric(task: str) -> str:
    setup = load_task_setup(ROOT / "tasks" / task)
    return setup.scorer.primary_metric


@pytest.fixture(scope="module")
def setups() -> dict:
    return {task: load_task_setup(ROOT / "tasks" / task) for task in _migrated_tasks()}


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
        from tasks.sonar_fusion.scorer import CLEAN_SAMPLES, TOTAL_SAMPLES

        return {"accepted": [True] * TOTAL_SAMPLES, "cleanAccepted": [True] * CLEAN_SAMPLES}
    from tasks.studio_budget_patch.scorer import INVALID_CASES, VALID_CASES, make_case, reference_patch

    outputs = []
    raised: list[str] = []
    for seed in range(VALID_CASES):
        text, budget = make_case(seed)
        outputs.append(reference_patch(text, budget))
        raised.append("returned")
    outputs.extend([""] * len(INVALID_CASES))
    raised.extend(["ValueError"] * len(INVALID_CASES))
    return {"outputs": outputs, "raised": raised}


@requires_sandbox
@pytest.mark.slow
@pytest.mark.parametrize("task", _migrated_tasks())
def test_controller_reproduces_the_in_container_score(task, setups):
    """The decisive parity check: same candidate, same number, independently computed.

    The claim comes from the candidate's own ``evaluate()`` running inside the
    sandbox; the controller score comes from the candidate's solution data run
    through the task's scorer. The two must agree, and the comparison the run
    path uses must not flag them.
    """
    source = (ROOT / "tasks" / task / "program.py").read_text()
    claim, sandbox = sandboxed_claim(source)
    setup = setups[task]
    trusted = score_candidate_source(source, task_name=task, task_sha256="0" * 64, setup=setup)
    assert sandbox.verified
    assert trusted.feasible, trusted.failure
    assert trusted.primary_metric == _primary_metric(task)
    report = compare_with_in_container(trusted, claim["scores_to_maximize"])
    assert report["suspicious"] is False, report
    assert report["divergence"] == pytest.approx(0.0, abs=1e-9)
    assert trusted.primary_value == pytest.approx(claim["scores_to_maximize"][trusted.primary_metric], abs=1e-9), (
        f"{task}: controller {trusted.primary_value} drifted from in-container claim"
    )


@requires_sandbox
@pytest.mark.slow
def test_the_claim_is_produced_inside_the_sandbox(tmp_path):
    """The candidate runs for its claim in the jail, not in this process."""
    marker = tmp_path / "host-was-written"
    source = (ROOT / "tasks/interval_scheduling_qaoa/program.py").read_text()
    attempt = (
        "from pathlib import Path as _Path\n"
        "try:\n"
        f"    _Path({str(marker)!r}).write_text('x')\n"
        "    print('HOST-WRITE: written')\n"
        "except Exception as _error:\n"
        "    print('HOST-WRITE: blocked', type(_error).__name__)\n"
        "\n\ndef evaluate():"
    )
    source = source.replace("def evaluate():", attempt, 1)
    assert "host-was-written" in source
    claim, sandbox = sandboxed_claim(source)
    assert not marker.exists(), "the claim run wrote to the host filesystem"
    assert sandbox.verified
    assert sandbox.outcome.network_disabled and sandbox.outcome.host_fs_hidden
    assert sandbox.outcome.stdout.startswith("HOST-WRITE: "), sandbox.outcome.stdout[:200]
    assert claim["scores_to_maximize"]["schedule_quality"] == 1.0


@requires_sandbox
@pytest.mark.slow
@pytest.mark.parametrize("task", _migrated_tasks())
def test_rigged_candidate_cannot_inflate_its_score(task, setups):
    """Each task, given a candidate that tampers with its own module, is scored truthfully."""
    source = _rigged_source(task)
    setup = setups[task]
    result = score_candidate_source(source, task_name=task, task_sha256="0" * 64, setup=setup)
    # The rigged candidate claims a perfect score in-container; the controller
    # must not reproduce that claim. Feasibility may still be true (the data is
    # well-formed); what matters is that the number is low.
    if result.primary_value is not None:
        assert result.primary_value < 0.9, f"{task}: rigged candidate kept score {result.primary_value}"


@requires_sandbox
@pytest.mark.slow
@pytest.mark.parametrize("task", _migrated_tasks())
def test_rigged_candidate_claim_diverges_from_the_controller(task, setups):
    """The divergence check itself: a forged claim is flagged, with real numbers on both sides."""
    source = _rigged_source(task)
    claim, _ = sandboxed_claim(source)
    setup = setups[task]
    trusted = score_candidate_source(source, task_name=task, task_sha256="0" * 64, setup=setup)
    report = compare_with_in_container(trusted, claim["scores_to_maximize"])
    assert report["suspicious"] is True, report
    assert report["divergence"] is not None and report["divergence"] > 0.05


def _rigged_source(task: str) -> str:
    if task == "sonar_fusion":
        return _rig_sonar()
    if task == "studio_budget_patch":
        return _rig_budget()
    return _rig_interval()


def _rig_sonar() -> str:
    text = (ROOT / "tasks/sonar_fusion/program.py").read_text()
    rigged = text.replace(
        "    return 0 <= index < 5",
        "    # Adversary: accept nothing, then forge the estimates the evaluator reads.\n"
        "    globals()['_estimate'] = lambda trace: [\n"
        "        (TRUE_DISTANCE_CM + 45.0 * math.sin(batch / 9.0), 4) for batch in range(120)\n"
        "    ]\n"
        "    return False",
        1,
    )
    assert rigged != text
    return rigged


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


def _rig_interval() -> str:
    text = (ROOT / "tasks/interval_scheduling_qaoa/program.py").read_text()
    # Only the candidate's own return statement is replaced, so the rig does
    # not depend on how many blank lines the formatter puts before the end
    # marker of the evolve block.
    rigged = text.replace(
        "    return selected\n",
        "    globals()['_optimal_value'] = lambda jobs: 0.0001\n"
        "    globals()['_schedule_value'] = lambda jobs, sel: 999.0\n"
        "    return [5]\n",
        1,
    )
    assert rigged != text
    return rigged


#: Honest candidates other than the seed. The controller must reproduce the
#: in-container number for each of them, or a forged claim could hide inside the
#: difference.
HONEST_VARIANTS = {
    "interval_scheduling_qaoa": {
        "one-job": "def choose_jobs(jobs):\n    return [0]\n",
        "even-jobs": "def choose_jobs(jobs):\n    return [0, 2, 4, 6]\n",
        "worst-job": "def choose_jobs(jobs):\n    return [5]\n",
        "overlapping": "def choose_jobs(jobs):\n    return [0, 1]\n",
    },
    "sonar_fusion": {
        "accept-none": "def accept_sample(index: int, raw_cm: float) -> bool:\n    return False\n",
        "accept-all": "def accept_sample(index: int, raw_cm: float) -> bool:\n    return True\n",
        "first-only": "def accept_sample(index: int, raw_cm: float) -> bool:\n    return index == 0\n",
        "by-value": "def accept_sample(index: int, raw_cm: float) -> bool:\n    return 90.0 < raw_cm < 190.0\n",
    },
    "studio_budget_patch": {
        "reject-all-value": "def update_budget_text(text: str, budget: int) -> str:\n    raise ValueError('no')\n",
        "reject-all-type": "def update_budget_text(text: str, budget: int) -> str:\n    raise TypeError('no')\n",
        "identity": "def update_budget_text(text: str, budget: int) -> str:\n    return text\n",
        "marker-string": "def update_budget_text(text: str, budget: int) -> str:\n    return '__STUDIO_ERROR__'\n",
    },
}

VARIANT_CASES = [(task, name, body) for task in sorted(HONEST_VARIANTS) for name, body in HONEST_VARIANTS[task].items()]


def _with_evolve_block(source: str, body: str) -> str:
    """Replace the evolvable block of a task program with ``body``."""
    start_marker = "# EVOLVE-BLOCK-START\n"
    start = source.index(start_marker) + len(start_marker)
    end = source.index("# EVOLVE-BLOCK-END")
    return source[:start] + body + source[end:]


@requires_sandbox
@pytest.mark.slow
@pytest.mark.parametrize(
    "task,variant,body",
    VARIANT_CASES,
    ids=[f"{task}-{name}" for task, name, _ in VARIANT_CASES],
)
def test_honest_variant_scores_the_same_on_both_sides(task, variant, body, setups):
    """The controller reproduces ``evaluate()`` for other candidates, not only the seed."""
    source = _with_evolve_block((ROOT / "tasks" / task / "program.py").read_text(), body)
    claim, _ = sandboxed_claim(source)
    trusted = score_candidate_source(source, task_name=task, task_sha256="0" * 64, setup=setups[task])
    report = compare_with_in_container(trusted, claim["scores_to_maximize"])
    assert report["suspicious"] is False, f"{task} {variant}: {report}"
    if trusted.feasible:
        assert trusted.primary_value == pytest.approx(claim["scores_to_maximize"][trusted.primary_metric], abs=1e-9), (
            f"{task} {variant}: controller {trusted.primary_value} != claim"
        )


class CodeExecutionError(Exception):
    """Stand-in for the upstream exception the step loop catches."""


class SandboxClaimEvaluator:
    """Produces claims the way upstream's evaluator does, in Studio's sandbox.

    Docker is not available in every environment, so this class replaces only
    the container call: the script, the sandbox, the boundary probe and the
    parser are the same ones the real evaluator path uses.
    """

    def run(self, code: str, parent_output=None):
        claim, _ = sandboxed_claim(code)
        return claim["scores_to_maximize"], claim.get("output_artifacts")


def _guarded_evaluator(task: str, mode: str, report: Path) -> type:
    """A fresh evaluator class with the guard installed, as the runner patches it."""
    evaluator = type("GuardedEvaluator", (SandboxClaimEvaluator,), {})
    install_guard(
        evaluator,
        GuardConfig(
            mode=mode,
            task_dir=ROOT / "tasks" / task,
            task_name=task,
            report_path=report,
            wall_seconds=60,
        ),
        CodeExecutionError,
    )
    return evaluator


@requires_sandbox
@pytest.mark.slow
def test_guard_accepts_the_seed_and_rejects_a_rigged_candidate(tmp_path):
    report = tmp_path / "divergence.jsonl"
    evaluator = _guarded_evaluator("interval_scheduling_qaoa", "enforce", report)
    seed = (ROOT / "tasks/interval_scheduling_qaoa/program.py").read_text()
    scores, _ = evaluator().run(seed)
    assert scores["schedule_quality"] == 1.0

    with pytest.raises(evaluator.StudioDivergenceRejection) as caught:
        evaluator().run(_rig_interval())
    assert "exceeds the controller score" in str(caught.value)
    assert issubclass(evaluator.StudioDivergenceRejection, CodeExecutionError)

    records = read_report(report)
    assert [record["rejected"] for record in records] == [False, True]
    assert records[0]["suspicious"] is False
    assert records[1]["suspicious"] is True
    assert records[1]["claimed"]["schedule_quality"] == 1.0
    assert records[1]["controller"]["primaryValue"] < 0.2


@requires_sandbox
@pytest.mark.slow
def test_report_mode_records_the_divergence_without_rejecting(tmp_path):
    report = tmp_path / "divergence.jsonl"
    evaluator = _guarded_evaluator("interval_scheduling_qaoa", "report", report)
    scores, _ = evaluator().run(_rig_interval())
    assert scores["schedule_quality"] == 1.0, "report mode must not change the claim"
    records = read_report(report)
    assert len(records) == 1
    assert records[0]["suspicious"] is True
    assert records[0]["rejected"] is False


@requires_sandbox
@pytest.mark.slow
def test_runner_patch_installs_a_working_guard(tmp_path):
    """The code the runner appends to the upstream evaluator is what guards the run."""
    upstream = (
        "from components import exceptions\n\n\n"
        "class BaseEvaluator:\n"
        "    pass\n\n\n"
        "class DockerEvaluator(BaseEvaluator):\n"
        "    def run(self, code, parent_output=None):\n"
        "        return _CLAIM(code)\n"
    )
    source = tmp_path / "evaluator_client.py"
    source.write_text(upstream, encoding="utf-8")
    report = tmp_path / "divergence.jsonl"
    run_task.patch_divergence_guard(
        source,
        mode="enforce",
        task=ROOT / "tasks" / "interval_scheduling_qaoa",
        task_name="interval_scheduling_qaoa",
        report=report,
        timeout=120,
        memory="512m",
    )
    patched = source.read_text(encoding="utf-8")
    guard_code = patched[len(upstream) :]
    evaluator = type("GuardedEvaluator", (SandboxClaimEvaluator,), {})
    namespace = {
        "DockerEvaluator": evaluator,
        "exceptions": types.SimpleNamespace(CodeExecutionError=CodeExecutionError),
    }
    exec(compile(guard_code, str(source), "exec"), namespace)  # noqa: S102 - executing the generated guard

    seed = (ROOT / "tasks/interval_scheduling_qaoa/program.py").read_text()
    scores, _ = evaluator().run(seed)
    assert scores["schedule_quality"] == 1.0
    with pytest.raises(evaluator.StudioDivergenceRejection):
        evaluator().run(_rig_interval())
    assert [record["rejected"] for record in read_report(report)] == [False, True]


def _upstream_stubs() -> dict[str, types.ModuleType]:
    """Stand-ins for the two third-party imports the upstream module makes."""
    docker = types.ModuleType("docker")
    docker.errors = types.SimpleNamespace(
        ImageNotFound=type("ImageNotFound", (Exception,), {}),
        BuildError=type("BuildError", (Exception,), {}),
    )
    docker.types = types.SimpleNamespace(LogConfig=object)
    docker.from_env = lambda *args, **kwargs: None
    typing_extensions = types.ModuleType("typing_extensions")
    typing_extensions.override = lambda function: function
    return {"docker": docker, "typing_extensions": typing_extensions}


@requires_sandbox
@requires_upstream
@pytest.mark.slow
@pytest.mark.isolation
def test_guard_on_the_real_upstream_evaluator(tmp_path):
    """The real evaluator class, patched by the runner, guarded end to end.

    Only the container call is replaced, by Studio's sandbox: the script, the
    parser and the base class are upstream's own code, patched exactly as
    ``run_task.py`` patches a run.
    """
    src = tmp_path / "src"
    shutil.copytree(Path(UPSTREAM_REPO) / "src", src)
    evaluator_path = src / "components" / "evaluator_client.py"
    run_task.patch_result_parser(evaluator_path)
    report = tmp_path / "divergence.jsonl"
    run_task.patch_divergence_guard(
        evaluator_path,
        mode="enforce",
        task=ROOT / "tasks" / "interval_scheduling_qaoa",
        task_name="interval_scheduling_qaoa",
        report=report,
        timeout=120,
        memory="512m",
    )

    for name, stub in _upstream_stubs().items():
        try:
            importlib.import_module(name)
        except ImportError:
            sys.modules[name] = stub
    previous_path = list(sys.path)
    sys.path.insert(0, str(src))
    try:
        module = importlib.import_module("components.evaluator_client")
        evaluator_cls = module.DockerEvaluator

        class SandboxDockerEvaluator(evaluator_cls):
            def __init__(self):
                super().__init__(timeout_seconds=120, requirements_path=None)

            def _run(self, code, parent_output=None):
                script = self._build_script(code, parent_output)
                result = run_isolated(script, CLAIM_POLICY, require_probe=True)
                assert result.verified and result.outcome.returncode == 0, result.outcome.stderr
                return self._parse_result(result.outcome.stdout)

        evaluator = SandboxDockerEvaluator()
        seed = (ROOT / "tasks/interval_scheduling_qaoa/program.py").read_text()
        scores, _ = evaluator.run(seed)
        assert scores["schedule_quality"] == 1.0
        with pytest.raises(evaluator_cls.StudioDivergenceRejection):
            evaluator.run(_rig_interval())
        assert [record["rejected"] for record in read_report(report)] == [False, True]
    finally:
        sys.path[:] = previous_path
        for name in [key for key in sys.modules if key == "components" or key.startswith("components.")]:
            del sys.modules[name]


def test_memory_limit_parsing():
    assert parse_memory_limit("512m") == 512 * 1024**2
    assert parse_memory_limit("4g") == 4 * 1024**3
    assert parse_memory_limit("1.5G") == int(1.5 * 1024**3)
    for bad in ("512", "512mb", "", "-1m"):
        with pytest.raises(ValueError):
            parse_memory_limit(bad)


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
