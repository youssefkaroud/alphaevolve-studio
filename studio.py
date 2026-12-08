#!/usr/bin/env python3
"""Professional, offline-first terminal workbench for AlphaEvolve Studio."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from collections import deque
from datetime import datetime
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from studio_search.config import parse_studio_search

HERE = Path(__file__).resolve().parent
VERSION = "0.2.0-dev"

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
    print("Candidate execution: blocked until independent trusted scoring and adversarial isolation checks pass.")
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

    python_ok = sys.version_info >= (3, 10)
    print(f"{'OK' if python_ok else 'WARN'}  Python {sys.version.split()[0]} (requires 3.10+)")
    if not python_ok:
        issues += 1

    print(f"{'OK' if yaml is not None else 'WARN'}  PyYAML {'available' if yaml is not None else 'missing; schema validation will be skipped'}")
    docker = shutil.which("docker")
    if docker is None:
        print("WARN  Docker CLI not found; eval-only and live evaluation cannot run here")
    elif probe_docker:
        try:
            completed = subprocess.run(
                [docker, "info"], capture_output=True, text=True, timeout=5, check=False
            )
        except (OSError, subprocess.TimeoutExpired):
            completed = None
        if completed is not None and completed.returncode == 0:
            print("OK    Docker CLI and daemon are reachable")
        else:
            print("WARN  Docker CLI exists, but the daemon did not respond successfully")
    else:
        print(f"OK    Docker CLI found at {docker} (daemon not probed; use --probe-docker)")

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
                    capture_output=True, text=True, timeout=3, check=False,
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
    print("WARN  Candidate execution is separately blocked until trusted scoring and adversarial isolation gates pass.")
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
                    child for child in sorted(path.iterdir())
                    if child.is_dir() and (child / "task.yaml").is_file()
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
        result = request_optimizer.preview_request({
            "objective": str(metadata.get("metric") or ""),
            "taskContract": str(metadata.get("description") or ""),
            "protectedCode": program.read_text(encoding="utf-8"),
            "evaluator": "Evaluator remains embedded in protected program.py; this preview does not edit it.",
            "context": context,
        })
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


def _solve_task(task_arg: str, as_json: bool) -> int:
    """Run a task's local binary-quadratic solver without executing task code."""
    task = Path(task_arg).expanduser()
    if not task.is_absolute() and not task.exists():
        task = HERE / task
    task = task.resolve()
    config_path = task / "task.yaml"
    if not task.is_dir() or not config_path.is_file():
        print("Solve needs a task directory containing task.yaml.", file=sys.stderr)
        return 2
    try:
        config = _load_yaml(config_path)
        search = parse_studio_search(config)
    except (RuntimeError, ValueError) as exc:
        print(f"Task configuration is invalid: {exc}", file=sys.stderr)
        return 2
    if search is None or search.solver is None:
        print("This task has no studio_search.solver configuration.", file=sys.stderr)
        return 2

    settings = search.solver
    from studio_search.qubo import solve_qubo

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
        print(f"Local solver failed: {exc}", file=sys.stderr)
        return 2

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
    if as_json:
        print(json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False))
        return 0

    print(f"Local task solver: {result['task']}")
    print("=" * (18 + len(result["task"])))
    print(f"Problem: {settings.problem.name}")
    print(f"Method: {label}")
    print(f"Backend: {backend}")
    print(f"Objective: {solution.objective:.8g}")
    print(f"Best assignment: {solution.bitstring}")
    print("Selected variables: " + (", ".join(solution.selected_variables) or "(none)"))
    print(f"Objective evaluations / shots: {solution.evaluations}")
    if solution.exact_objective is not None:
        print(f"Exact classical reference: {solution.exact_objective:.8g}")
        if solution.exact_bitstrings:
            print("Exact reference assignments: " + ", ".join(solution.exact_bitstrings))
    if solution.qaoa_expected_objective is not None:
        print(f"QAOA expected objective at selected angles: {solution.qaoa_expected_objective:.8g}")
        print(f"Sampled mean objective: {solution.qaoa_sampled_mean:.8g}")
        print("QAOA angles (gamma, then beta): " + ", ".join(f"{angle:.6g}" for angle in solution.qaoa_parameters))
        top_samples = sorted(solution.sample_counts, key=lambda item: (-item[1], item[0]))[:8]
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
        print("Usage: python3 studio.py run TASK_DIR --repo /path/to/alphaevolve [run_task.py options]", file=sys.stderr)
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


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="studio.py",
        description="Offline-first terminal workbench for AlphaEvolve Studio.",
        epilog="Candidate execution is currently blocked pending trusted-scoring and isolation gates. Use 'python3 studio.py run --help' for dry-run and future terminal-run options.",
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
    doctor.add_argument("--probe-docker", action="store_true", help="Run read-only 'docker info' against the local daemon")

    subparsers.add_parser("test", help="Run the no-model standard-library regression suite")
    solve = subparsers.add_parser(
        "solve", help="Run a task-configured local genetic or QAOA solver without executing task code"
    )
    solve.add_argument("task", help="Task directory with studio_search.solver in task.yaml")
    solve.add_argument("--json", action="store_true", help="Emit machine-readable solver results")
    report = subparsers.add_parser("report", help="Show local run-log metadata; log contents stay hidden by default")
    report.add_argument("task", help="Task directory")
    report.add_argument("--tail", type=int, default=0, help="Explicitly display the last N log lines (may contain sensitive data)")

    request_preview = subparsers.add_parser(
        "request-preview", help="Estimate request size and preview safe context compaction offline"
    )
    request_preview.add_argument("task", help="Task directory")
    request_preview.add_argument("--context", help="Separate additional-context text file (default: TASK/request_context.txt)")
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
        return _solve_task(args.task, args.json)
    if args.command == "report":
        if args.tail < 0 or args.tail > 500:
            parser.error("--tail must be between 0 and 500")
        return _report(args.task, args.tail)
    if args.command == "request-preview":
        return _request_preview(args.task, args.context, args.json)
    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
