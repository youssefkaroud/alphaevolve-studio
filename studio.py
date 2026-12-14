#!/usr/bin/env python3
"""Professional, offline-first terminal workbench for AlphaEvolve Studio."""

from __future__ import annotations

import argparse
import getpass
import json
import os
import shutil
import subprocess
import sys
import time
from collections import deque
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import evaluation_readiness
import studio_platform
import studio_workspace
from studio_codec import (
    KIND_PROMPT,
    KIND_TRANSCRIPT,
    CodecError,
    decode_payload,
    encode_payload,
)
from studio_council import (
    MAX_SEAT_CALLS,
    build_prompt_pack,
    build_task_context,
    run_model_council,
    run_offline_council,
    validate_transcript,
)
from studio_council.context import INTENTS, build_architecture_context
from studio_ledger import LedgerError, LedgerStore, resolve_ledger_path
from studio_providers import PROVIDER_KINDS
from studio_search.config import parse_studio_search

HERE = studio_workspace.root()
VERSION = "0.2.0"
#: Oldest interpreter the project supports. The previous floor reached
#: end-of-life on 2026-10-01.
MIN_PYTHON = (3, 11)

try:
    import yaml  # Optional; declared in requirements-studio.txt for full validation.
except ImportError:  # pragma: no cover - covered by the fallback behaviour
    yaml = None


@dataclass
class ValidationResult:
    path: str
    ok: bool
    errors: list[str]
    warnings: list[str]


def _relative(path: Path) -> str:
    try:
        return str(path.resolve().relative_to(HERE))
    except ValueError:
        return str(path.resolve())


def _load_yaml(path: Path) -> Any:
    """Load task YAML with safe construction and duplicate-key rejection."""
    if yaml is None:
        raise RuntimeError("PyYAML is not installed; install requirements-studio.txt for schema validation.")

    class UniqueKeyLoader(yaml.SafeLoader):
        pass

    def construct_unique_mapping(loader: Any, node: Any, deep: bool = False) -> dict[Any, Any]:
        mapping: dict[Any, Any] = {}
        for key_node, value_node in node.value:
            key = loader.construct_object(key_node, deep=deep)
            try:
                duplicate = key in mapping
            except TypeError as exc:
                raise ValueError("YAML mapping keys must be hashable scalars") from exc
            if duplicate:
                raise ValueError(f"Duplicate YAML key: {key!r}")
            mapping[key] = loader.construct_object(value_node, deep=deep)
        return mapping

    UniqueKeyLoader.add_constructor(
        yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG,
        construct_unique_mapping,
    )
    try:
        return yaml.load(path.read_text(encoding="utf-8"), Loader=UniqueKeyLoader)
    except (OSError, UnicodeError, yaml.YAMLError, ValueError) as exc:
        raise ValueError(f"Could not parse {path}: {exc}") from exc


def _metadata(path: Path) -> dict[str, Any]:
    """Read best-effort catalog metadata without executing task code."""
    config_path = path / "task.yaml"
    folder_name = path.name
    result: dict[str, Any] = {
        "name": folder_name,
        "metric": "—",
        "budget": None,
        "description": "",
    }
    if not config_path.is_file():
        return result

    if yaml is not None:
        try:
            config = _load_yaml(config_path)
            if isinstance(config, dict):
                result["name"] = config.get("name") or folder_name
                problem = config.get("problem_spec")
                if isinstance(problem, dict):
                    result["metric"] = problem.get("main_metric_name") or "—"
                    description = problem.get("problem_description")
                    if isinstance(description, str):
                        result["description"] = description
                budget = config.get("budget")
                if isinstance(budget, dict):
                    result["budget"] = budget.get("num_llm_calls")
                return result
        except (ValueError, RuntimeError):
            pass

    # A small display-only fallback keeps the catalog useful without PyYAML.
    text = config_path.read_text(encoding="utf-8", errors="replace")
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("name:"):
            result["name"] = stripped.partition(":")[2].strip().strip("\"'") or folder_name
        elif stripped.startswith("main_metric_name:"):
            result["metric"] = stripped.partition(":")[2].strip().strip("\"'") or "—"
        elif stripped.startswith("num_llm_calls:"):
            raw = stripped.partition(":")[2].strip()
            result["budget"] = int(raw) if raw.isdigit() else None
    return result


def _outside_a_checkout() -> str | None:
    """Say where the command looked, when that place is not a Studio checkout."""
    if studio_workspace.is_checkout(HERE):
        return None
    if os.environ.get(studio_workspace.ROOT_ENV, "").strip():
        return (
            f"{studio_workspace.ROOT_ENV} is set to {HERE}, which is not a Studio checkout, so no task, template "
            "or evidence file was found there; point it at a checkout, or unset it and run the command inside one."
        )
    return (
        f"{HERE} is not a Studio checkout, so no task, template or evidence file was found there; "
        f"run the command inside a checkout, or set {studio_workspace.ROOT_ENV} to its path."
    )


def discover_assets(kind: str = "all") -> list[dict[str, Any]]:
    assets: list[dict[str, Any]] = []
    sources = (("task", HERE / "tasks"), ("template", HERE / "templates"))
    for category, directory in sources:
        if kind not in ("all", category) or not directory.is_dir():
            continue
        for path in sorted(directory.iterdir(), key=lambda item: item.name.casefold()):
            if not path.is_dir() or not (path / "program.py").is_file() or not (path / "task.yaml").is_file():
                continue
            info = _metadata(path)
            assets.append(
                {
                    "kind": category,
                    "slug": path.name,
                    "name": str(info["name"]),
                    "metric": str(info["metric"]),
                    "budget": info["budget"],
                    "path": _relative(path),
                    "description": str(info["description"]),
                }
            )
    return assets


def _validate_config(task_dir: Path, errors: list[str], warnings: list[str]) -> None:
    config_path = task_dir / "task.yaml"
    if not config_path.is_file():
        errors.append("Missing task.yaml")
        return
    if yaml is None:
        warnings.append("PyYAML missing; task.yaml schema check skipped (install requirements-studio.txt).")
        return
    try:
        config = _load_yaml(config_path)
    except (ValueError, RuntimeError) as exc:
        errors.append(str(exc))
        return

    if not isinstance(config, dict):
        errors.append("task.yaml must contain a top-level mapping")
        return
    name = config.get("name")
    if not isinstance(name, str) or not name.strip():
        errors.append("Top-level name must be a non-empty string")
    elif not all(character.isalnum() or character in "_-" for character in name):
        errors.append("Top-level name may contain only letters, numbers, underscores, and hyphens")

    problem = config.get("problem_spec")
    if not isinstance(problem, dict):
        errors.append("problem_spec must be a mapping")
    else:
        program_path = problem.get("program_path")
        if program_path != "program.py":
            errors.append("problem_spec.program_path must be 'program.py' for this Studio runner")
        if not isinstance(problem.get("problem_description"), str) or not problem["problem_description"].strip():
            errors.append("problem_spec.problem_description must be a non-empty string")
        if not isinstance(problem.get("main_metric_name"), str) or not problem["main_metric_name"].strip():
            errors.append("problem_spec.main_metric_name must be a non-empty string")

    budget = config.get("budget")
    if not isinstance(budget, dict):
        errors.append("budget must be a mapping")
    else:
        calls = budget.get("num_llm_calls")
        if isinstance(calls, bool) or not isinstance(calls, int) or not 1 <= calls <= 500:
            errors.append("budget.num_llm_calls must be an integer from 1 to 500")
        coroutines = budget.get("num_coroutines")
        if isinstance(coroutines, bool) or not isinstance(coroutines, int) or coroutines < 1:
            errors.append("budget.num_coroutines must be a positive integer")
        elif coroutines > 8:
            warnings.append("num_coroutines is greater than 8; concurrent calls may affect provider spend and quota")

    modules = config.get("modules")
    required_modules = ("database", "prompt_sampler", "llm", "evaluator", "logger")
    if not isinstance(modules, dict):
        errors.append("modules must be a mapping")
    else:
        for module_name in required_modules:
            if not isinstance(modules.get(module_name), str) or not modules[module_name].strip():
                errors.append(f"modules.{module_name} must be a non-empty string")

    try:
        parse_studio_search(config)
    except ValueError as exc:
        errors.append(str(exc))

    requirements_path = task_dir / "requirements.txt"
    if not requirements_path.is_file():
        warnings.append("requirements.txt is absent; this is allowed for standard-library-only tasks")


def validate_task_directory(path: Path | str) -> ValidationResult:
    task_dir = Path(path).expanduser().resolve()
    errors: list[str] = []
    warnings: list[str] = []
    if not task_dir.is_dir():
        return ValidationResult(_relative(task_dir), False, ["Task directory does not exist"], warnings)

    _validate_config(task_dir, errors, warnings)
    program = task_dir / "program.py"
    if not program.is_file():
        errors.append("Missing program.py")
    else:
        try:
            import run_task

            run_task.validate_program(program)
        except SystemExit as exc:
            errors.append(str(exc) or "Static program validation failed")
        except Exception as exc:  # Report an unexpected validator issue without executing task code.
            errors.append(f"Static program validation failed: {exc}")

    if not (task_dir / "README.md").is_file():
        warnings.append("README.md is absent")
    return ValidationResult(_relative(task_dir), not errors, errors, warnings)


def _print_catalog(kind: str, as_json: bool) -> int:
    assets = discover_assets(kind)
    if as_json:
        print(json.dumps(assets, indent=2))
        return 0
    if not assets:
        print("No task/template directories found.")
        hint = _outside_a_checkout()
        if hint:
            print(hint, file=sys.stderr)
        return 0

    title = "Studio Catalog"
    print(title)
    print("=" * len(title))
    for category in ("task", "template"):
        subset = [asset for asset in assets if asset["kind"] == category]
        if not subset:
            continue
        label = "TASKS" if category == "task" else "TEMPLATES"
        print(f"\n{label}")
        print(f"{'SLUG':<22} {'OBJECTIVE':<22} {'CALLS':>6}  PATH")
        print(f"{'-' * 22} {'-' * 22} {'-' * 6}  {'-' * 28}")
        for asset in subset:
            budget = str(asset["budget"]) if asset["budget"] is not None else "—"
            metric = asset["metric"]
            if len(metric) > 22:
                metric = metric[:19] + "..."
            print(f"{asset['slug']:<22} {metric:<22} {budget:>6}  {asset['path']}")
    print("\nCatalog metadata is read-only; task code is not executed.")
    return 0


def _print_dashboard() -> int:
    tasks = discover_assets("task")
    templates = discover_assets("template")
    recent_logs = sum(1 for task in tasks if (HERE / task["path"] / "runs" / "latest_run.log").is_file())
    print(f"AlphaEvolve Studio {VERSION} | Local Workbench")
    print("=" * 55)
    print(f"Workspace: {HERE}")
    print(f"Inventory: {len(tasks)} task(s) | {len(templates)} template(s) | {recent_logs} latest-run log(s)")
    print("Mode: offline-first. Dashboard, catalog, validation, previews, and tests make no model/API calls.")
    readiness = evaluation_readiness.current_readiness()
    open_gates = [gate["label"] for gate in readiness["gates"] if not gate["passed"]]
    if readiness["executionAllowed"]:
        print("Candidate execution: ready on this host (every gate passes).")
    else:
        print("Candidate execution: blocked; open gates: " + ", ".join(open_gates) + ".")
    print("Spend guard: future live model runs still require --allow-paid-model-calls; that is not a spending cap.")
    print("Score-integrity: parser hardening is defense-in-depth, not a trusted scoring boundary.")
    print("\nQuick actions:")
    print("  python3 studio.py catalog")
    print("  python3 studio.py doctor --repo /path/to/alphaevolve")
    print("  python3 studio.py validate")
    print("  python3 studio.py request-preview tasks/my_task")
    print("  python3 studio.py solve tasks/interval_scheduling_qaoa")
    print("  python3 studio.py new my_task --type scheduling")
    print("  python3 studio.py run tasks/my_task --repo /path/to/alphaevolve --dry-run")
    print("  python3 studio.py test")
    return 0


def _doctor(repo_arg: str | None, probe_docker: bool) -> int:
    print("AlphaEvolve Studio diagnostics (read-only; no provider/API request is made)")
    print("=" * 75)
    issues = 0

    hint = _outside_a_checkout()
    if hint:
        print(f"WARN  {hint}")
        issues += 1

    python_ok = sys.version_info >= MIN_PYTHON
    print(
        f"{'OK' if python_ok else 'WARN'}  Python {sys.version.split()[0]} (requires {MIN_PYTHON[0]}.{MIN_PYTHON[1]}+)"
    )
    if not python_ok:
        issues += 1

    print(
        f"{'OK' if yaml is not None else 'WARN'}  PyYAML {'available' if yaml is not None else 'missing; schema validation will be skipped'}"
    )
    if studio_platform.is_wsl():
        version = studio_platform.wsl_version()
        print(f"INFO  Platform: Windows Subsystem for Linux {version}" if version else "INFO  Platform: WSL")
        for note in studio_platform.advice(HERE):
            print(f"WARN  {note}")
            issues += 1
        opener = studio_platform.browser_command("http://127.0.0.1:8765/")
        if opener is None:
            print("WARN  No program was found to open a local page in the Windows browser; open its address by hand")
        else:
            print(f"INFO  Local pages open in the Windows browser through {opener[0]}")
    docker = shutil.which("docker")
    if docker is None:
        print("WARN  Docker CLI not found; eval-only and live evaluation cannot run here")
    elif probe_docker:
        answered, _detail = evaluation_readiness.probe_docker_daemon(docker)
        if answered:
            print("OK    Docker CLI and daemon are reachable")
        else:
            print("WARN  Docker CLI exists, but the daemon did not respond successfully")
    else:
        print(
            f"OK    Docker CLI found at {docker} (this check did not probe the daemon; the gate and --probe-docker do)"
        )

    repo_value = repo_arg or os.environ.get("ALPHAEVOLVE_REPO")
    if not repo_value:
        print("WARN  Official AlphaEvolve clone not configured (pass --repo or set ALPHAEVOLVE_REPO)")
    else:
        repo = Path(repo_value).expanduser().resolve()
        if (repo / "src" / "run.py").is_file():
            commit = "unknown revision"
            try:
                result = subprocess.run(
                    ["git", "-C", str(repo), "rev-parse", "--short", "HEAD"],
                    capture_output=True,
                    text=True,
                    timeout=3,
                    check=False,
                )
                if result.returncode == 0:
                    commit = result.stdout.strip()
            except (OSError, subprocess.TimeoutExpired):
                pass
            print(f"OK    Official runner found at {repo} ({commit})")
        else:
            print(f"WARN  No src/run.py found under {repo}")

    print(f"INFO  GEMINI_API_KEY is {'set (value hidden)' if os.environ.get('GEMINI_API_KEY') else 'not set'}")
    print("INFO  Live calls remain blocked without an explicit per-run consent flag.")
    readiness = evaluation_readiness.current_readiness(repo_value)
    open_gates = [gate["label"] for gate in readiness["gates"] if not gate["passed"]]
    if readiness["executionAllowed"]:
        print(
            "OK    Candidate execution gates pass (trusted scoring, adversarial isolation, Docker, upstream checkout)"
        )
    else:
        print("WARN  Candidate execution is blocked; open gates: " + ", ".join(open_gates))
    print("INFO  Docker evaluation and model-driven runs were not started by this diagnostic.")
    return 1 if issues else 0


def _validate(paths: list[str], as_json: bool) -> int:
    if paths:
        targets: list[Path] = []
        for raw in paths:
            path = Path(raw).expanduser()
            if not path.is_absolute() and not path.exists():
                path = HERE / path
            path = path.resolve()
            if path in {(HERE / "tasks").resolve(), (HERE / "templates").resolve()}:
                targets.extend(
                    child for child in sorted(path.iterdir()) if child.is_dir() and (child / "task.yaml").is_file()
                )
            else:
                targets.append(path)
    else:
        targets = [Path(asset["path"]) for asset in discover_assets()]
        targets = [path if path.is_absolute() else HERE / path for path in targets]

    results = [validate_task_directory(path) for path in targets]
    if as_json:
        print(json.dumps([asdict(result) for result in results], indent=2))
    else:
        if not results:
            print("No tasks or templates found to validate.")
            hint = _outside_a_checkout()
            if hint:
                print(hint, file=sys.stderr)
            return 1
        for result in results:
            label = "PASS" if result.ok else "FAIL"
            print(f"{label}  {result.path}")
            for error in result.errors:
                print(f"      ERROR: {error}")
            for warning in result.warnings:
                print(f"      NOTE: {warning}")
        passed = sum(result.ok for result in results)
        print(f"\nResult: {passed}/{len(results)} passed; candidate code was parsed, not executed on the host.")
    return 0 if results and all(result.ok for result in results) else 1


def _run_tests() -> int:
    command = [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"]
    return subprocess.run(command, cwd=HERE, check=False).returncode


def _request_preview(task_arg: str, context_arg: str | None, as_json: bool) -> int:
    """Preview exact-duplicate removal from a separate context file only."""
    import request_optimizer

    task = Path(task_arg).expanduser()
    if not task.is_absolute() and not task.exists():
        task = HERE / task
    task = task.resolve()
    program = task / "program.py"
    config = task / "task.yaml"
    if not task.is_dir() or not program.is_file() or not config.is_file():
        print("Request preview needs a task directory with program.py and task.yaml.", file=sys.stderr)
        return 2

    if context_arg:
        context_path = Path(context_arg).expanduser()
        if not context_path.is_absolute() and not context_path.exists():
            context_path = HERE / context_path
        context_path = context_path.resolve()
    else:
        context_path = task / "request_context.txt"
    protected_paths = {program.resolve(), config.resolve()}
    requirements = task / "requirements.txt"
    if requirements.exists():
        protected_paths.add(requirements.resolve())
    if context_path in protected_paths:
        print("Request context must be separate from program.py, task.yaml, and requirements.txt.", file=sys.stderr)
        return 2
    if context_path.exists():
        try:
            context = context_path.read_text(encoding="utf-8")
        except (OSError, UnicodeError) as exc:
            print(f"Could not read request context: {exc}", file=sys.stderr)
            return 2
    else:
        context = ""

    metadata = _metadata(task)
    try:
        result = request_optimizer.preview_request(
            {
                "objective": str(metadata.get("metric") or ""),
                "taskContract": str(metadata.get("description") or ""),
                "protectedCode": program.read_text(encoding="utf-8"),
                "evaluator": "Evaluator remains embedded in protected program.py; this preview does not edit it.",
                "context": context,
            }
        )
    except (OSError, UnicodeError, ValueError, TypeError) as exc:
        print(f"Request preview failed: {exc}", file=sys.stderr)
        return 2

    if as_json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0

    metrics = result["metrics"]
    print(f"Request-size preview: {task.name}")
    print("=" * 50)
    print(
        f"Estimated supplied-field tokens: {metrics['estimatedTokensBefore']} -> "
        f"{metrics['estimatedTokensAfter']} ({metrics['estimatedReductionPercent']:.1f}% heuristic reduction)"
    )
    print(f"Exact duplicate context blocks found: {metrics['duplicateBlocksRemoved']}")
    print("Task contract, program/evaluator and source files are unchanged.")
    print("No provider call was made. The original context remains the default fallback.")
    if not context:
        print(f"No context file found at {context_path}; preview is an estimate of the task fields only.")
    if result["removedBlocks"]:
        print("\nRemoved duplicate blocks (review before selecting compact context):")
        for index, block in enumerate(result["removedBlocks"], start=1):
            print(f"\n[{index}]\n{block}")
    print("\nCompacted context preview (not selected automatically):")
    print("-" * 50)
    print(result["compactedContext"] or "(empty)")
    print("\nUse --request-context PATH --compact-request-context only after reviewing the preview.")
    return 0


def _resolve_task_path(task_arg: str) -> Path:
    task = Path(task_arg).expanduser()
    if not task.is_absolute() and not task.exists():
        task = HERE / task
    return task.resolve()


def _compute_solve_bundle(task_arg: str) -> tuple[dict[str, Any], dict[str, Any], int]:
    """Run the declarative solver without printing; raises ValueError/RuntimeError on bad input."""
    task = _resolve_task_path(task_arg)
    config_path = task / "task.yaml"
    if not task.is_dir() or not config_path.is_file():
        raise ValueError("Solve needs a task directory containing task.yaml.")
    try:
        config = _load_yaml(config_path)
        search = parse_studio_search(config)
    except (RuntimeError, ValueError) as exc:
        raise ValueError(f"Task configuration is invalid: {exc}") from exc
    if search is None or search.solver is None:
        raise ValueError("This task has no studio_search.solver configuration.")

    settings = search.solver
    from studio_search.qubo import solve_qubo

    started = time.perf_counter()
    try:
        solution = solve_qubo(
            settings.problem,
            method=settings.method,
            seed=settings.seed,
            shots=settings.shots,
            grid_size=settings.grid_size,
            population_size=settings.population_size,
            generations=settings.generations,
        )
    except (ArithmeticError, ValueError) as exc:
        raise ValueError(f"Local solver failed: {exc}") from exc
    duration_ms = max(0, round((time.perf_counter() - started) * 1000))

    if settings.method == "qaoa":
        backend = "local statevector simulator (classical CPU)"
        label = "QAOA p=1"
    elif settings.method == "hybrid":
        backend = "local statevector simulator (classical CPU) + genetic algorithm"
        label = "hybrid QAOA p=1 + genetic search"
    else:
        backend = "classical genetic algorithm"
        label = "genetic search"
    result = {
        "task": str(config.get("name") or task.name),
        "problem": settings.problem.name,
        "method": settings.method,
        "method_label": label,
        "backend": backend,
        "quantum_hardware_used": False,
        "candidate_code_executed": False,
        "provider_calls_made": False,
        "solution": solution.to_dict(),
    }
    return result, config, duration_ms


def _record_solve_result(
    *,
    task_name: str,
    config: dict[str, Any],
    result: dict[str, Any],
    duration_ms: int,
    db: str | None,
    idempotency_key: str | None,
) -> dict[str, Any]:
    store = LedgerStore(db or resolve_ledger_path(HERE))
    try:
        return store.record_solve_bundle(
            task_name=task_name,
            task_config=config,
            solve_result=result,
            duration_ms=duration_ms,
            idempotency_prefix=idempotency_key,
            execution_allowed=bool(evaluation_readiness.current_readiness(HERE).get("executionAllowed")),
        )
    finally:
        store.close()


def _solve_task(
    task_arg: str,
    as_json: bool,
    *,
    record: bool = False,
    db: str | None = None,
    idempotency_key: str | None = None,
) -> int:
    """Run a task's local binary-quadratic solver without executing task code."""
    if idempotency_key is not None:
        if not record:
            print("--idempotency-key needs --record; nothing is written to the ledger without it.", file=sys.stderr)
            return 2
        if not idempotency_key.strip():
            print("--idempotency-key must not be empty.", file=sys.stderr)
            return 2
    try:
        result, config, duration_ms = _compute_solve_bundle(task_arg)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    receipt: dict[str, Any] | None = None
    if record:
        try:
            receipt = _record_solve_result(
                task_name=str(result["task"]),
                config=config,
                result=result,
                duration_ms=duration_ms,
                db=db,
                idempotency_key=idempotency_key,
            )
        except LedgerError as exc:
            print(f"Ledger rejected solve recording [{exc.code}]: {exc}", file=sys.stderr)
            return 2
        # Keep stdout solver output stable; recording receipt goes to stderr.
        if receipt["run"]["idempotentReplay"]:
            print(
                f"Ledger: replayed run {receipt['run']['id']} and {len(receipt['scores'])} provenance-bound score(s) "
                f"under the same idempotency key; no new rows.",
                file=sys.stderr,
            )
        else:
            print(
                f"Ledger: recorded run {receipt['run']['id']} and {len(receipt['scores'])} provenance-bound score(s) "
                f"(best-of-shots, analytic expectation if present, and exact baseline stay separate).",
                file=sys.stderr,
            )
    solution = result["solution"]
    if as_json:
        print(json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False))
        return 0

    print(f"Local task solver: {result['task']}")
    print("=" * (18 + len(result["task"])))
    print(f"Problem: {result['problem']}")
    print(f"Method: {result['method_label']}")
    print(f"Backend: {result['backend']}")
    print(f"Objective: {solution['objective']:.8g}")
    print(f"Best assignment: {solution['bitstring']}")
    print("Selected variables: " + (", ".join(solution["selected_variables"]) or "(none)"))
    print(f"Objective evaluations / shots: {solution['evaluations']}")
    if solution["exact_objective"] is not None:
        print(f"Exact classical reference: {solution['exact_objective']:.8g}")
        if solution["exact_bitstrings"]:
            print("Exact reference assignments: " + ", ".join(solution["exact_bitstrings"]))
    else:
        print(
            "No exact reference: this problem is too large to check every combination, so the answer is not proven best."
        )
    if solution["qaoa_expected_objective"] is not None:
        print(f"QAOA expected objective at selected angles: {solution['qaoa_expected_objective']:.8g}")
        print(f"Sampled mean objective: {solution['qaoa_sampled_mean']:.8g}")
        print("QAOA angles (gamma, then beta): " + ", ".join(f"{angle:.6g}" for angle in solution["qaoa_parameters"]))
        top_samples = sorted(solution["sample_counts"].items(), key=lambda item: (-item[1], item[0]))[:8]
        print("Most frequent samples: " + ", ".join(f"{bits} × {count}" for bits, count in top_samples))
    print("No task program, model provider, or quantum hardware was executed.")
    return 0


def _report(task_arg: str, tail: int) -> int:
    task = Path(task_arg).expanduser()
    if not task.is_absolute() and not task.exists():
        task = HERE / task
    log_path = task.resolve() / "runs" / "latest_run.log"
    if not log_path.is_file():
        print(f"No run log found at {log_path}")
        return 0
    stat_result = log_path.stat()
    print(f"Run log: {log_path}")
    print(f"Size: {stat_result.st_size} bytes")
    last_modified = datetime.fromtimestamp(stat_result.st_mtime).astimezone().isoformat(timespec="seconds")
    print(f"Last modified: {last_modified}")
    if tail:
        print("\nWARNING: run logs may contain sensitive data; review before sharing.")
        print("-" * 68)
        with log_path.open("r", encoding="utf-8", errors="replace") as stream:
            lines = deque(stream, maxlen=tail)
        print("".join(lines), end="")
    else:
        print("Log contents were not displayed. Use --tail N to inspect them locally.")
    return 0


def _dispatch_new(args: list[str]) -> int:
    import new_task

    return new_task.main(args)


def _dispatch_run(args: list[str]) -> int:
    if args == ["--help"]:
        return subprocess.run([sys.executable, str(HERE / "run_task.py"), "--help"], check=False).returncode
    if not args:
        print(
            "Usage: python3 studio.py run TASK_DIR --repo /path/to/alphaevolve [run_task.py options]", file=sys.stderr
        )
        return 2

    task, *run_args = args
    has_repo = any(argument == "--repo" or argument.startswith("--repo=") for argument in run_args)
    repo_from_env = os.environ.get("ALPHAEVOLVE_REPO")
    if not has_repo and repo_from_env:
        run_args.extend(["--repo", repo_from_env])
        has_repo = True
    if not has_repo:
        print("Pass --repo /path/to/alphaevolve or set ALPHAEVOLVE_REPO.", file=sys.stderr)
        return 2

    command = ["bash", str(HERE / "run_secure.sh"), task, *run_args]
    return subprocess.run(command, cwd=HERE, check=False).returncode


def _read_transcript_input(source: str, fmt: str, *, max_bytes: int = 240_000) -> Any:
    """Read a transcript in JSON, TOON, or XML and return the same plain mapping."""
    if source == "-":
        data = sys.stdin.buffer.read(max_bytes + 1)
    else:
        path = Path(source).expanduser()
        if not path.is_file() or path.stat().st_size > max_bytes:
            raise LedgerError(f"Transcript must be an existing file of at most {max_bytes} bytes (or '-' for stdin).")
        data = path.read_bytes()
    if len(data) > max_bytes:
        raise LedgerError(f"Transcript exceeds {max_bytes} bytes.")
    if fmt == "json":
        try:
            return json.loads(data.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise LedgerError("Input is not valid UTF-8 JSON.") from exc
    try:
        return decode_payload(fmt, data, kind=KIND_TRANSCRIPT, max_bytes=max_bytes)
    except CodecError as exc:
        raise LedgerError(str(exc)) from exc


def _read_json_input(source: str, *, max_bytes: int = 1_500_000) -> Any:
    if source == "-":
        raw = sys.stdin.buffer.read(max_bytes + 1)
    else:
        path = Path(source).expanduser()
        if not path.is_file() or path.stat().st_size > max_bytes:
            raise LedgerError(f"JSON input must be an existing file of at most {max_bytes} bytes (or '-' for stdin).")
        raw = path.read_bytes()
    if len(raw) > max_bytes:
        raise LedgerError(f"JSON input exceeds {max_bytes} bytes.")
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise LedgerError("Input is not valid UTF-8 JSON.") from exc


def _emit_json(payload: Any) -> None:
    print(json.dumps(payload, indent=2, ensure_ascii=False, allow_nan=False))


def _emit_formatted(payload: Any, fmt: str | None, *, kind: str) -> None:
    """Print JSON by default; TOON/XML only when explicitly requested."""
    if not fmt or fmt == "json":
        _emit_json(payload)
        return
    try:
        sys.stdout.write(encode_payload(fmt, payload, kind=kind) + "\n")
    except CodecError as exc:
        raise LedgerError(str(exc)) from exc


def _frame_council_context(args: argparse.Namespace) -> Any:
    summary = None
    if getattr(args, "solve", False):
        if not args.task:
            raise LedgerError("--solve requires a task directory.")
        summary, _, _ = _compute_solve_bundle(args.task)
        summary = summary["solution"]
    if args.task:
        task_path = _resolve_task_path(args.task)
        if not task_path.is_dir():
            raise LedgerError(f"Task directory not found: {args.task}")
        return build_task_context(
            task_path,
            intent=args.intent,
            question=args.question,
            solver_summary=summary,
            repo=HERE,
        )
    if args.intent not in ("architecture_review", "task_review"):
        raise LedgerError(f"Intent '{args.intent}' requires a task directory.")
    if getattr(args, "solve", False):
        raise LedgerError("--solve requires a task directory.")
    goal = args.question or (
        "Review AlphaEvolve Studio architecture: separate necessary components from unnecessary ones, "
        "preserve fail-closed execution and provenance-bound scores, and keep default local startup minimal."
    )
    return build_architecture_context(goal=goal, question=args.question)


def _model_seat_client(args: argparse.Namespace) -> tuple[Any, Any]:
    """Build the provider client for model seats: consent first, then a hidden key prompt.

    Only the *name* of the key variable travels in flags and configuration. The
    value is read from the environment, or typed at a terminal with no echo.
    """
    from studio_providers import llm_client as adapter
    from studio_providers import provider_from_namespace

    if not args.allow_paid_model_calls:
        raise LedgerError(
            "Refusing a model-driven council without --allow-paid-model-calls; that is consent, not a spending cap."
        )
    config = provider_from_namespace(args)
    key_env = config.api_key_env or ""
    if not os.environ.get(key_env):
        if not sys.stdin.isatty():
            raise LedgerError(
                f"{key_env} is absent from the environment (provider '{config.provider}'); set it, pass "
                "--api-key-env NAME, or run this from a terminal to be prompted with hidden input."
            )
        entered = getpass.getpass(f"{config.label} key for {key_env} (input hidden): ")
        if not entered.strip():
            raise LedgerError(f"No key was entered for {key_env}.")
        os.environ[key_env] = entered.strip()
    os.environ.update(config.environment_overrides())
    return adapter.build_client(), config


def _print_council_human(transcript: dict[str, Any]) -> None:
    synthesis = transcript["synthesis"]
    model_seats = transcript.get("modelSeats")
    print(
        "Five-Mindset Studio Council (advisory, model seats)"
        if model_seats
        else "Five-Mindset Studio Council (advisory, offline)"
    )
    print("=" * 46)
    print(f"Intent: {transcript['intent']}")
    print(f"Verdict: {synthesis['verdict'].upper()}")
    if synthesis["vetoedBy"]:
        print("Vetoed by: " + ", ".join(synthesis["vetoedBy"]))
    print(synthesis["summary"])
    print(f"\n{synthesis['consensusNote']}")
    for position in transcript["positions"]:
        print(f"  - {position['seat']:<10} {position['vote']:<8} {position['summary']}")
    for title, key in (
        ("Necessary", "necessary"),
        ("Not necessary", "notNecessary"),
        ("Optional / deferred", "optional"),
        ("Gaps (not passes)", "gaps"),
    ):
        items = synthesis[key]
        if not items:
            continue
        print(f"\n{title}:")
        for item in items:
            seat = item.get("seat", "council")
            print(f"  - [{seat}] {item['statement']}")
    if synthesis["dropped"]:
        print(f"\nDropped challenges ({len(synthesis['dropped'])}):")
        for item in synthesis["dropped"]:
            print(f"  - {item.get('reason')}")
    print("\nVerification plan:")
    for command in synthesis["verificationPlan"]:
        print(f"  $ {command}")
    safety = transcript["safety"]
    print(
        f"\nSafety: executionAllowed={str(safety['executionAllowed']).lower()}, "
        f"candidateCodeExecuted={str(safety['candidateCodeExecuted']).lower()}, "
        f"providerCallsMade={str(safety['providerCallsMade']).lower()}, "
        f"quantumHardwareUsed={str(safety['quantumHardwareUsed']).lower()}."
    )
    if isinstance(model_seats, dict):
        provider = model_seats.get("provider") or {}
        print(
            f"\nModel seats: {provider.get('provider', 'unspecified')} / {provider.get('model', 'unspecified')}; "
            f"{model_seats['callsMade']} provider call(s) of at most {model_seats['maxCalls']}."
        )
        for entry in model_seats["seats"]:
            detail = f" ({entry['reason']})" if entry.get("reason") else ""
            print(f"  - {entry['seat']:<10} {entry['status']}{detail}")


def _council_command(args: argparse.Namespace) -> int:
    started = time.perf_counter()
    try:
        if args.prompt_pack and args.model_seats:
            raise LedgerError(
                "--prompt-pack exports a brief and makes no model call; it cannot be combined with --model-seats."
            )
        if args.model_seats and not 1 <= args.max_model_calls <= MAX_SEAT_CALLS:
            raise LedgerError(f"--max-model-calls must be an integer from 1 to {MAX_SEAT_CALLS}.")
        if args.record and args.model_seats:
            raise LedgerError(
                "A model-seat deliberation makes provider calls, which the local ledger boundary refuses to "
                "record; save the transcript instead (--json), or record the rule-based deliberation without "
                "--model-seats."
            )
        context = _frame_council_context(args)
        if args.prompt_pack:
            pack = build_prompt_pack(context)
            if args.markdown:
                sys.stdout.write(pack["markdown"])
            else:
                _emit_formatted(pack, args.emit, kind=KIND_PROMPT)
            return 0
        if args.model_seats:
            client, config = _model_seat_client(args)
            transcript = run_model_council(
                context,
                client=client,
                max_calls=args.max_model_calls,
                model_name=config.model,
                provider=config.to_dict(),
            )
        else:
            transcript = run_offline_council(context)
        duration_ms = max(0, round((time.perf_counter() - started) * 1000))
        receipt = None
        if args.record:
            store = LedgerStore(args.db or resolve_ledger_path(HERE))
            try:
                receipt = store.record_council_bundle(
                    transcript=transcript,
                    duration_ms=duration_ms,
                )
            finally:
                store.close()
    except (LedgerError, ValueError) as exc:
        code = getattr(exc, "code", "invalid_request")
        print(f"Council error [{code}]: {exc}", file=sys.stderr)
        return 2

    if args.json or args.emit:
        _emit_formatted(transcript, args.emit, kind=KIND_TRANSCRIPT)
    else:
        _print_council_human(transcript)
    if receipt is not None:
        print(
            f"Ledger: recorded council session {receipt['session']['id']} and run {receipt['run']['id']} "
            "(advisory only; gates unchanged).",
            file=sys.stderr,
        )
    return 0


def _council_ingest_command(args: argparse.Namespace) -> int:
    started = time.perf_counter()
    try:
        raw = _read_transcript_input(args.transcript, args.format, max_bytes=240_000)
        readiness = evaluation_readiness.current_readiness(HERE)
        task_info = raw.get("task") if isinstance(raw, dict) else None
        task_name = task_info.get("name") if isinstance(task_info, dict) else None
        evidence_packet = None
        expected_sha = None
        if args.task or task_name:
            candidate = _resolve_task_path(args.task or f"tasks/{task_name}")
            if not (candidate / "task.yaml").is_file():
                raise LedgerError("Transcript names a task that is not present locally; cannot verify its digest.")
            framed = build_task_context(candidate, repo=HERE)
            evidence_packet = framed.evidence
            expected_sha = framed.task_sha256
        validated = validate_transcript(
            raw,
            readiness=readiness,
            evidence_packet=evidence_packet,
            expected_task_sha256=expected_sha,
        )
        duration_ms = max(0, round((time.perf_counter() - started) * 1000))
        store = LedgerStore(args.db or resolve_ledger_path(HERE))
        try:
            receipt = store.record_council_bundle(
                transcript=validated,
                duration_ms=duration_ms,
                idempotency_prefix=args.idempotency_key,
            )
        finally:
            store.close()
    except LedgerError as exc:
        print(f"Transcript rejected [{exc.code}]: {exc}", file=sys.stderr)
        return 2
    _emit_json(
        {
            "accepted": True,
            "session": receipt["session"],
            "runId": receipt["run"]["id"],
            "consensusIsAdvisory": True,
            "executionAllowed": receipt["session"]["readinessExecutionAllowed"],
            "note": "Stored as an advisory transcript; readiness gates and score trust tiers were not modified.",
        }
    )
    return 0


def _ledger_command(args: argparse.Namespace) -> int:
    store = LedgerStore(args.db or resolve_ledger_path(HERE))
    try:
        action = args.ledger_action
        if action == "stats":
            payload: Any = store.stats()
        elif action == "server-upsert":
            body = _read_json_input(args.file)
            payload = store.register_server(body)
        elif action == "servers":
            payload = store.get_server(args.server_key) if args.server_key else store.list_servers()
        elif action == "run-record":
            payload = store.record_run(_read_json_input(args.file))
        elif action == "runs":
            payload = store.list_runs(
                limit=args.limit,
                server_key=args.server_key,
                run_kind=args.run_kind,
                task_name=args.task,
                status=args.status,
            )
        elif action == "score-record":
            payload = store.record_score(_read_json_input(args.file))
        elif action == "scores":
            payload = store.list_scores(
                limit=args.limit,
                task_name=args.task,
                metric_name=args.metric,
                trust_tier=args.trust_tier,
                subject_id=args.subject_id,
            )
        elif action == "rankings":
            payload = store.rank_scores(
                task_name=args.task,
                metric_name=args.metric,
                trust_tier=args.trust_tier,
                limit=args.limit,
            )
        elif action == "score-summary":
            payload = store.score_summary(task_name=args.task)
        elif action == "health":
            payload = store.health_summary(server_key=args.server_key)
        elif action == "councils":
            payload = (
                store.get_council_session(args.session_id)
                if args.session_id
                else store.list_council_sessions(
                    limit=args.limit, task_name=args.task, include_transcripts=args.transcripts
                )
            )
        else:  # pragma: no cover - argparse enforces choices
            raise LedgerError(f"Unknown ledger action: {action}")
    except LedgerError as exc:
        print(f"Ledger error [{exc.code}]: {exc}", file=sys.stderr)
        return 2
    finally:
        store.close()
    _emit_json(payload)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="studio.py",
        description="Offline-first terminal workbench for AlphaEvolve Studio.",
        epilog="Candidate execution is gated on trusted scoring, adversarial isolation, Docker and a separate AlphaEvolve checkout. Use 'python3 studio.py run --help' for dry-run and terminal-run options.",
    )
    parser.add_argument("--version", action="version", version=f"AlphaEvolve Studio {VERSION}")
    subparsers = parser.add_subparsers(dest="command")

    subparsers.add_parser("dashboard", aliases=["status"], help="Show the local workspace overview")
    catalog = subparsers.add_parser("catalog", help="List tasks and templates without executing them")
    catalog.add_argument("--kind", choices=("all", "task", "template"), default="all")
    catalog.add_argument("--json", action="store_true", help="Emit machine-readable JSON")

    validate = subparsers.add_parser("validate", help="Statically validate a task or every task/template")
    validate.add_argument("paths", nargs="*", help="Task/template directories; default validates the full catalog")
    validate.add_argument("--json", action="store_true", help="Emit machine-readable JSON")

    doctor = subparsers.add_parser("doctor", help="Check local prerequisites; never contacts a model provider")
    doctor.add_argument("--repo", help="Separate official AlphaEvolve checkout (or use ALPHAEVOLVE_REPO)")
    doctor.add_argument(
        "--probe-docker", action="store_true", help="Run read-only 'docker info' against the local daemon"
    )

    subparsers.add_parser("test", help="Run the no-model standard-library regression suite")
    solve = subparsers.add_parser(
        "solve", help="Run a task-configured local genetic or QAOA solver without executing task code"
    )
    solve.add_argument("task", help="Task directory with studio_search.solver in task.yaml")
    solve.add_argument("--json", action="store_true", help="Emit machine-readable solver results")
    solve.add_argument(
        "--record",
        action="store_true",
        help="Also record the run, solver score, QAOA expectation, and exact baseline in the local SQLite ledger",
    )
    solve.add_argument("--db", help="Ledger path (default: STUDIO_LEDGER_DB or .studio/ledger.sqlite3)")
    solve.add_argument(
        "--idempotency-key",
        help="Explicit retry prefix; with --record, a repeated key replays the recorded run instead of adding one",
    )

    council = subparsers.add_parser(
        "council",
        help="Deliberate as five Studio mindsets (offline) or export a single-model prompt pack",
    )
    council.add_argument("task", nargs="?", help="Optional task directory; omit for an architecture review")
    council.add_argument("--intent", choices=INTENTS, default=None, help="Deliberation intent")
    council.add_argument("--question", help="Specific review question or goal (max 2000 chars)")
    council.add_argument(
        "--solve",
        action="store_true",
        help="Run the task's declarative local solver first and attach its real output as evidence",
    )
    council.add_argument(
        "--prompt-pack",
        action="store_true",
        help="Export the single-model five-mindset brief instead of running the offline engine (no model call)",
    )
    output_group = council.add_mutually_exclusive_group()
    output_group.add_argument("--json", action="store_true", help="Emit full JSON transcript or prompt pack")
    output_group.add_argument("--markdown", action="store_true", help="With --prompt-pack, print only Markdown")
    council.add_argument(
        "--emit",
        choices=("json", "toon", "xml"),
        default=None,
        help="Wire format for --json/--prompt-pack output (default: json; JSON stays canonical)",
    )
    council.add_argument("--record", action="store_true", help="Persist the offline deliberation to the ledger")
    council.add_argument("--db", help="Ledger path (default: STUDIO_LEDGER_DB or .studio/ledger.sqlite3)")
    council.add_argument(
        "--model-seats",
        action="store_true",
        help="Let a model sit in each of the five seats (one provider call per seat; requires --allow-paid-model-calls)",
    )
    council.add_argument(
        "--allow-paid-model-calls",
        action="store_true",
        help="Consent to possible provider charges for this run; no spend cap is enforced",
    )
    council.add_argument(
        "--provider",
        choices=PROVIDER_KINDS,
        default=None,
        help="Model provider for --model-seats (default: gemini)",
    )
    council.add_argument(
        "--model",
        default=None,
        help="Model slug for --model-seats (default: the provider's documented default)",
    )
    council.add_argument(
        "--base-url",
        default=None,
        help="Base URL for an OpenAI-compatible or Anthropic endpoint; loopback only with --provider custom",
    )
    council.add_argument(
        "--api-key-env",
        default=None,
        help="Name of the environment variable holding the provider key (never the key itself)",
    )
    council.add_argument(
        "--max-model-calls",
        type=int,
        default=MAX_SEAT_CALLS,
        help=f"Most provider calls one run may make (1-{MAX_SEAT_CALLS}; default {MAX_SEAT_CALLS})",
    )

    ingest = subparsers.add_parser(
        "council-ingest",
        help="Validate and store a single-model five-mindset transcript without weakening gates",
    )
    ingest.add_argument("transcript", help="Transcript file, or '-' for stdin (max 240000 bytes)")
    ingest.add_argument(
        "--format",
        choices=("json", "toon", "xml"),
        default="json",
        help="Transcript wire format (JSON by default; TOON and XML decode to the same validated object model)",
    )
    ingest.add_argument("--task", help="Task directory to verify against (default: tasks/<transcript.task.name>)")
    ingest.add_argument("--db", help="Ledger path (default: STUDIO_LEDGER_DB or .studio/ledger.sqlite3)")
    ingest.add_argument("--idempotency-key", help="Explicit retry prefix")

    ledger = subparsers.add_parser("ledger", help="Inspect or append to the provenance-bound SQLite ledger")
    ledger_sub = ledger.add_subparsers(dest="ledger_action", required=True)
    for name in (
        "stats",
        "servers",
        "server-upsert",
        "runs",
        "run-record",
        "scores",
        "score-record",
        "rankings",
        "score-summary",
        "health",
        "councils",
    ):
        sub = ledger_sub.add_parser(name)
        sub.add_argument("--db", help="Ledger path (default: STUDIO_LEDGER_DB or .studio/ledger.sqlite3)")
        if name in ("server-upsert", "run-record", "score-record"):
            sub.add_argument("--file", required=True, help="JSON payload file, or '-' for stdin")
        if name in ("servers", "runs", "health"):
            sub.add_argument("--server-key", help="Filter or fetch by serverKey")
        if name in ("runs", "scores", "rankings", "councils"):
            sub.add_argument("--limit", type=int, default=50)
        if name in ("runs", "scores", "rankings", "score-summary", "councils"):
            required_task = name == "rankings"
            sub.add_argument("--task", required=required_task, help="Task slug")
        if name == "runs":
            sub.add_argument("--run-kind")
            sub.add_argument("--status")
        if name in ("scores", "rankings"):
            sub.add_argument("--metric", default="objective" if name == "rankings" else None)
            sub.add_argument("--trust-tier")
        if name == "scores":
            sub.add_argument("--subject-id")
        if name == "councils":
            sub.add_argument("--session-id", help="Fetch one session including its transcript")
            sub.add_argument("--transcripts", action="store_true", help="Include transcripts in list output")
    report = subparsers.add_parser("report", help="Show local run-log metadata; log contents stay hidden by default")
    report.add_argument("task", help="Task directory")
    report.add_argument(
        "--tail", type=int, default=0, help="Explicitly display the last N log lines (may contain sensitive data)"
    )

    request_preview = subparsers.add_parser(
        "request-preview", help="Estimate request size and preview safe context compaction offline"
    )
    request_preview.add_argument("task", help="Task directory")
    request_preview.add_argument(
        "--context", help="Separate additional-context text file (default: TASK/request_context.txt)"
    )
    request_preview.add_argument("--json", action="store_true", help="Emit machine-readable preview JSON")

    subparsers.add_parser("new", help="Scaffold a task (options are provided by new_task.py)")
    subparsers.add_parser("run", help="Dry-run or request a terminal run (candidate execution is readiness-gated)")
    return parser


def main(argv: list[str] | None = None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    if not arguments:
        return _print_dashboard()
    if arguments[0] == "new":
        return _dispatch_new(arguments[1:])
    if arguments[0] == "run":
        return _dispatch_run(arguments[1:])

    parser = build_parser()
    args = parser.parse_args(arguments)
    if args.command in (None, "dashboard", "status"):
        return _print_dashboard()
    if args.command == "catalog":
        return _print_catalog(args.kind, args.json)
    if args.command == "validate":
        return _validate(args.paths, args.json)
    if args.command == "doctor":
        return _doctor(args.repo, args.probe_docker)
    if args.command == "test":
        return _run_tests()
    if args.command == "solve":
        return _solve_task(
            args.task,
            args.json,
            record=args.record,
            db=args.db,
            idempotency_key=args.idempotency_key,
        )
    if args.command == "council":
        if args.intent is None:
            args.intent = (
                "prompt_pack"
                if args.prompt_pack
                else ("architecture_review" if not args.task else ("local_solve" if args.solve else "task_review"))
            )
        return _council_command(args)
    if args.command == "council-ingest":
        return _council_ingest_command(args)
    if args.command == "ledger":
        return _ledger_command(args)
    if args.command == "report":
        if args.tail < 0 or args.tail > 500:
            parser.error("--tail must be between 0 and 500")
        return _report(args.task, args.tail)
    if args.command == "request-preview":
        return _request_preview(args.task, args.context, args.json)
    parser.print_help()
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except BrokenPipeError:  # e.g. `studio.py council ... | head`
        try:
            sys.stdout.close()
        finally:
            raise SystemExit(0)
