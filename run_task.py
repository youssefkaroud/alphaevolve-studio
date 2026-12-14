#!/usr/bin/env python3
"""Prepare or, once approved, run an AlphaEvolve task through the local runner.

Candidate execution currently fails closed until trusted-scoring and isolation
readiness gates pass. Dry-run, static preflight and request-context preview make
no model call. A dry run also runs no candidate code unless ``--trusted-scoring
report`` or ``enforce`` is given, which scores the seed program inside the
isolation sandbox; every other run defaults to ``enforce``.

During a live run the controller score is compared with every in-container
claim, for the seed and for each evolved candidate, by the divergence guard
installed into the temporary evaluator.
"""

import argparse
import ast
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import evaluation_readiness
import studio_aspects
from request_optimizer import MAX_FIELD_BYTES, compact_context
from studio_providers import ProviderConfig, ProviderConfigError, provider_from_namespace
from studio_search.config import CandidateSearchConfig, parse_studio_search

HERE = Path(__file__).resolve().parent


def validate_program(program: Path) -> None:
    """Perform static preflight checks without executing task code on the host."""
    try:
        source = program.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(program))
    except (OSError, UnicodeError, SyntaxError) as exc:
        raise SystemExit(f"Static validation failed for {program}: {exc}") from exc

    start_marker = "# EVOLVE-BLOCK-START"
    end_marker = "# EVOLVE-BLOCK-END"
    lines = source.splitlines()
    start_lines = [index for index, line in enumerate(lines) if line.strip() == start_marker]
    end_lines = [index for index, line in enumerate(lines) if line.strip() == end_marker]
    if source.count(start_marker) != 1 or source.count(end_marker) != 1 or len(start_lines) != 1 or len(end_lines) != 1:
        raise SystemExit(f"{program} must contain exactly one standalone EVOLVE block.")
    if start_lines[0] >= end_lines[0]:
        raise SystemExit(f"{program} has an incorrectly ordered EVOLVE block.")
    if not any(line.strip() and not line.lstrip().startswith("#") for line in lines[start_lines[0] + 1 : end_lines[0]]):
        raise SystemExit(f"{program} has an empty EVOLVE block.")

    defines_evaluate = any(isinstance(node, ast.FunctionDef) and node.name == "evaluate" for node in tree.body)
    if not defines_evaluate:
        raise SystemExit(f"{program} must define a top-level evaluate() function.")


def install_provider_adapter(source: Path, config: ProviderConfig) -> None:
    """Copy Studio's provider adapter over components/llm_client.py in the temp tree.

    The adapter keeps upstream's ``GenAILLMClient`` name and
    ``generate``/``generate_async``/``get_state``/``set_state`` surface, and
    exposes ``StudioProviderLLMClient`` / ``StudioAnthropicLLMClient`` for
    non-Gemini providers. Nothing secret is written: only a header comment
    naming the provider and environment-variable *name*.
    """
    from studio_providers import llm_client as adapter_module

    adapter_source = Path(adapter_module.__file__).read_text(encoding="utf-8")
    banner = (
        '"""Studio provider adapter (generated copy; see THIRD_PARTY_NOTICES.md).\n'
        f"provider: {config.provider}\n"
        f"providerKind: {config.kind}\n"
        f"model: {config.model}\n"
        f"apiKeyEnv: {config.api_key_env} (name only; value never stored here)\n"
        '"""\n'
    )
    source.write_text(banner + adapter_source, encoding="utf-8")


def update_budget_text(text: str, budget: int) -> str:
    """Return task YAML with only the direct num_llm_calls value overridden."""
    if isinstance(budget, bool) or not isinstance(budget, int) or not 1 <= budget <= 500:
        raise ValueError("budget must be an integer between 1 and 500")

    header = re.search(r"(?m)^budget:[ \t]*(?:#.*)?\r?$", text)
    if header is None:
        raise ValueError("Could not find the top-level budget section in task.yaml")

    remainder = text[header.end() :]
    next_section = re.search(r"(?m)^[A-Za-z_][A-Za-z0-9_-]*:", remainder)
    block_end = header.end() + next_section.start() if next_section else len(text)
    block = text[header.end() : block_end]
    lines = block.splitlines(keepends=True)

    parsed_lines = []
    for line in lines:
        if line.endswith("\r\n"):
            parsed_lines.append((line[:-2], "\r\n"))
        elif line.endswith(("\r", "\n")):
            parsed_lines.append((line[:-1], line[-1:]))
        else:
            parsed_lines.append((line, ""))

    base_indent = None
    for body, _ending in parsed_lines:
        if not body.strip() or body.lstrip(" \t").startswith("#"):
            continue
        first_key = re.match(r"^([ \t]+)[A-Za-z_][A-Za-z0-9_-]*[ \t]*:", body)
        if first_key is None:
            raise ValueError("Malformed top-level budget mapping")
        base_indent = first_key.group(1)
        break
    if base_indent is None:
        raise ValueError("Missing top-level budget fields")

    target_key = re.compile(rf"^{re.escape(base_indent)}num_llm_calls[ \t]*:")
    target_indices = [index for index, (body, _ending) in enumerate(parsed_lines) if target_key.match(body)]
    if len(target_indices) != 1:
        raise ValueError("Expected exactly one direct budget.num_llm_calls field")

    target_index = target_indices[0]
    body, ending = parsed_lines[target_index]
    value = re.fullmatch(
        rf"({re.escape(base_indent)}num_llm_calls[ \t]*:[ \t]*)"
        r"(\d+)([ \t]*(?:#[^\r\n]*)?)",
        body,
    )
    if value is None:
        raise ValueError("Malformed budget.num_llm_calls value")
    parsed_lines[target_index] = (f"{value.group(1)}{budget}{value.group(3)}", ending)
    updated = "".join(updated_body + updated_ending for updated_body, updated_ending in parsed_lines)
    return text[: header.end()] + updated + text[block_end:]


def patch_budget(source: Path, budget: int) -> None:
    """Apply a per-run budget override to a temporary task configuration."""
    try:
        updated = update_budget_text(source.read_text(encoding="utf-8"), budget)
    except (OSError, UnicodeError, ValueError) as exc:
        raise SystemExit(str(exc)) from exc
    source.write_text(updated, encoding="utf-8")


def patch_evaluator(source: Path, timeout: int, memory: str) -> None:
    text = source.read_text(encoding="utf-8")
    old = "_EVALUATORS[config.modules.evaluator]()"
    new = (
        "_EVALUATORS[config.modules.evaluator]("
        f"timeout_seconds={timeout}, mem_limit={memory!r}, "
        "requirements_path='requirements.txt')"
    )
    if old not in text:
        raise SystemExit("Could not patch the official Docker evaluator configuration.")
    source.write_text(text.replace(old, new, 1), encoding="utf-8")


def patch_request_context(source: Path) -> None:
    """Append only the explicitly selected context file before each model call."""
    text = source.read_text(encoding="utf-8")
    anchor = "      llm_sample = await llm.generate_async(prompt)"
    if text.count(anchor) != 1 or text.count("import traceback") != 1:
        raise SystemExit("Unsupported upstream prompt-to-model path; request context was not patched.")
    text = text.replace("import traceback", "import traceback\nfrom pathlib import Path", 1)
    replacement = (
        "      context_path = Path(__file__).resolve().parent / 'studio_request_context.txt'\n"
        "      if context_path.is_file():\n"
        "        request_context = context_path.read_text(encoding='utf-8')\n"
        "        if request_context:\n"
        "          prompt = prompt + '\\n\\n# Additional context\\n' + request_context\n" + anchor
    )
    updated = text.replace(anchor, replacement, 1)
    try:
        compile(updated, str(source), "exec")
    except SyntaxError as exc:
        raise SystemExit(f"Patched upstream request-context path did not compile: {exc}") from exc
    source.write_text(updated, encoding="utf-8")


def resolve_scoring_mode(requested: str | None, *, dry_run: bool) -> str:
    """Return the controller-scoring mode this invocation will use.

    A dry run is a wiring check: it runs no candidate code unless trusted
    scoring is asked for explicitly. Every other run keeps ``enforce``.
    """
    if requested is not None:
        return requested
    return "off" if dry_run else "enforce"


def dry_run_summary(trusted_report: dict | None) -> str:
    """The last line of a dry run, true on every host.

    Trusted scoring runs the seed's candidate runner in an isolation backend,
    which is a Docker container where the namespaces backend is unavailable.
    """
    if not trusted_report or not trusted_report.get("applied"):
        return "Dry run passed; no Docker container or model call was started, and no candidate code was run."
    sandbox = (trusted_report.get("evaluation") or {}).get("sandbox")
    if not sandbox:
        return (
            "Dry run passed; no model call was started. Trusted scoring could not start a sandbox, "
            "so no candidate code was run."
        )
    where = {
        "namespaces": "in the namespaces sandbox",
        "docker": "in a Docker container",
    }.get(sandbox.get("backend"), "in the isolation sandbox")
    return f"Dry run passed; no model call was started. Trusted scoring ran the seed program {where}."


def _run_trusted_scoring(
    *,
    task: Path,
    program: Path,
    task_name: str,
    mode: str,
    dry_run: bool = False,
) -> dict | None:
    """Score the seed program on the controller side before the run starts.

    This is the second opinion that makes ``trusted-scoring`` meaningful: the
    candidate's own ``evaluate()`` runs inside the container with the candidate
    present, so its numbers are advisory. Here the candidate's *data* is
    extracted in an isolation sandbox and scored by task code the candidate
    cannot reach.

    Never raises for a scoring problem: a failure to score is recorded and
    reported. In ``enforce`` mode a failed trusted score aborts the run before
    any Docker/model work, because continuing would mean acting on a number the
    controller could not confirm.

    The in-container claim does not exist yet at this point. During the run the
    divergence guard recomputes this score for the seed and for every evolved
    candidate and compares it with the claim the evaluator returns.
    """
    try:
        from studio_isolation import IsolationPolicy
        from studio_trusted.runner_bridge import (
            TrustedWiringError,
            compare_with_in_container,
            load_task_setup,
            score_candidate_source,
            summarise,
        )
    except ImportError as error:  # pragma: no cover - depends on install layout
        print(f"Trusted scoring unavailable: {error}", file=sys.stderr)
        return None

    try:
        setup = load_task_setup(task)
    except TrustedWiringError as error:
        message = f"Trusted scoring skipped: {error}"
        print(message, file=sys.stderr)
        if mode == "enforce":
            raise SystemExit("Refusing to run with --trusted-scoring enforce: " + str(error)) from error
        return {"requested": mode, "applied": False, "reason": str(error)}

    candidate_source = program.read_text(encoding="utf-8")
    import hashlib
    import json as _json

    task_sha256 = hashlib.sha256(
        (task / "program.py").read_bytes() if (task / "program.py").is_file() else candidate_source.encode()
    ).hexdigest()

    controller = score_candidate_source(
        candidate_source,
        task_name=task_name,
        task_sha256=task_sha256,
        setup=setup,
        policy=IsolationPolicy(wall_seconds=60, cpu_seconds=40),
    )

    # No in-container claim exists at this point: the upstream evaluator has not
    # run, so the comparison records the controller score alone. The claim is
    # compared during the run by the guard installed with patch_divergence_guard.
    in_container = None
    comparison = compare_with_in_container(controller, in_container)

    print("Trusted scoring (" + mode + "): " + summarise(controller, comparison), file=sys.stderr)
    print(
        "Trusted provenance: candidate="
        + controller.provenance.get("candidateSha256", "?")[:16]
        + " scorer="
        + controller.provenance.get("scorerSha256", "?")[:16],
        file=sys.stderr,
    )

    report = {
        "requested": mode,
        "applied": True,
        "scorer": setup.scorer.name,
        "evaluation": controller.to_dict(),
        "comparison": comparison,
    }

    if mode == "enforce" and not dry_run and (not controller.feasible or comparison.get("suspicious")):
        raise SystemExit(
            "Refusing to continue with --trusted-scoring enforce: the controller could not "
            "confirm the candidate's score ("
            + (controller.failure or "the controller did not confirm a feasible score")
            + "). No evaluator container or model call was started."
        )

    if args_json_path := os.environ.get("STUDIO_TRUSTED_SCORING_REPORT"):
        Path(args_json_path).write_text(_json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")

    return report


def validate_candidate_execution_readiness(
    *,
    dry_run: bool,
    repo: str | Path | None = None,
) -> None:
    """Fail closed before the Studio runner starts a candidate run.

    A dry run starts none. Trusted scoring, when a dry run asks for it, runs
    the seed program only inside the isolation sandbox.
    """
    if dry_run:
        return
    readiness = evaluation_readiness.current_readiness(repo)
    if readiness["executionAllowed"]:
        return
    blockers = [gate for gate in readiness["gates"] if not gate["passed"]]
    details = "\n".join(f"- {gate['label']}: {gate['detail']}" for gate in blockers)
    raise SystemExit(
        "Candidate execution is blocked by the Studio readiness gate. "
        "No candidate code was run and no model/API call was made.\n" + details
    )


# The source-text fragment below adapts Google LLC's AlphaEvolve parser under
# Apache-2.0; the temporary-copy change is documented in THIRD_PARTY_NOTICES.md.
def patch_result_parser(source: Path) -> None:
    """Reject multiple in-band result delimiters in the temporary upstream copy."""
    text = source.read_text(encoding="utf-8")
    vulnerable = '''  def _parse_result(self, output: str) -> Any:
    """Parses the result from container stdout."""
    if self._RESULT_SEPARATOR not in output:
      raise RuntimeError(f'Result separator not found in output: {output}')

    result_json = output.split(self._RESULT_SEPARATOR)[-1].strip()
    return json.loads(result_json)'''
    hardened = '''  def _parse_result(self, output: str) -> Any:
    """Parses exactly one in-band result; duplicate delimiters are rejected."""
    result_parts = output.split(self._RESULT_SEPARATOR)
    if len(result_parts) != 2:
      raise RuntimeError(
          f'Expected exactly one result separator; found {len(result_parts) - 1}.'
      )
    result_json = result_parts[1].strip()
    return json.loads(result_json)'''
    if text.count(vulnerable) != 1:
        raise SystemExit(
            "Unsupported upstream DockerEvaluator result parser; review its "
            "score-integrity behaviour before proceeding."
        )
    source.write_text(text.replace(vulnerable, hardened, 1), encoding="utf-8")


def patch_divergence_guard(
    source: Path,
    *,
    mode: str,
    task: Path,
    task_name: str,
    report: Path,
    timeout: int,
    memory: str,
) -> None:
    """Wrap the temporary evaluator so every in-container claim is compared.

    The upstream evaluator returns ``scores_to_maximize`` computed by the
    candidate's own ``evaluate()``. The wrapper recomputes the score on the
    controller side from the same candidate source and compares the two numbers
    for the seed and for every evolved candidate. ``studio_trusted/divergence.py``
    defines the two modes and what a rejection does.

    The recomputation is capped at the isolation platform ceiling, which is
    lower than the evaluator's own per-candidate timeout; the caller is told
    when the two differ.
    """
    from studio_isolation.policy import MAX_WALL_SECONDS
    from studio_trusted.divergence import parse_memory_limit

    text = source.read_text(encoding="utf-8")
    if "class DockerEvaluator(" not in text or "from components import exceptions" not in text:
        raise SystemExit("Unsupported upstream evaluator layout; the divergence guard was not installed.")

    wall_seconds = timeout + 60
    if wall_seconds > MAX_WALL_SECONDS:
        print(
            f"Trusted scoring: the evaluator allows {timeout}s per candidate but the controller "
            f"recomputation is capped at {MAX_WALL_SECONDS}s; a slower candidate cannot be confirmed.",
            file=sys.stderr,
        )
    config = {
        "mode": mode,
        "taskDir": str(task),
        "taskName": task_name,
        "reportPath": str(report),
        "wallSeconds": min(wall_seconds, MAX_WALL_SECONDS),
        "memoryBytes": parse_memory_limit(memory),
    }
    guard = (
        "\n\n# Studio divergence guard (generated copy; see THIRD_PARTY_NOTICES.md).\n"
        "import sys as _studio_sys\n"
        f"_studio_sys.path.insert(0, {str(HERE)!r})\n"
        "from studio_trusted.divergence import install_guard as _studio_install_guard\n"
        f"_studio_install_guard(DockerEvaluator, {config!r}, exceptions.CodeExecutionError)\n"
    )
    updated = text + guard
    try:
        compile(updated, str(source), "exec")
    except SyntaxError as exc:
        raise SystemExit(f"Patched upstream evaluator did not compile: {exc}") from exc
    source.write_text(updated, encoding="utf-8")


def summarise_divergence_report(report: Path) -> tuple[int, int] | None:
    """Return ``(compared, rejected)`` for a run, or ``None`` when unreadable."""
    from studio_trusted.divergence import DivergenceGuardError, read_report

    if not report.is_file():
        return None
    try:
        records = read_report(report)
    except (DivergenceGuardError, OSError, UnicodeError) as error:
        print(f"Trusted scoring: could not read {report}: {error}", file=sys.stderr)
        return None
    return len(records), sum(1 for record in records if record.get("rejected"))


def patch_genetic_candidate_search(
    alpha_evolve_source: Path,
    components_dir: Path,
    settings: CandidateSearchConfig,
) -> None:
    """Install Studio's tournament-selected population in a temporary runner.

    Only the copied upstream source is changed. The database delegates program
    generation to AlphaEvolve's existing LLM/diff step and evaluation to its
    existing evaluator. The initial hooks were inspected against upstream
    snapshot c426949; unsupported source layouts fail closed.
    """
    if settings.method != "genetic":
        return
    population_source = HERE / "studio_search" / "genetic_population.py"
    if not population_source.is_file() or not alpha_evolve_source.is_file():
        raise SystemExit("Studio genetic candidate-search adapter is missing.")
    components_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(population_source, components_dir / "studio_genetic_population.py")
    shim = (
        "\n".join(
            [
                "from components.studio_genetic_population import GeneticPopulationDatabase as _GeneticPopulationDatabase",
                "",
                "",
                "class GeneticPopulationDatabase(_GeneticPopulationDatabase):",
                "    def __init__(self, initial_population, main_metric_name):",
                "        super().__init__(",
                "            initial_population,",
                "            main_metric_name,",
                f"            population_size={settings.population_size},",
                f"            tournament_size={settings.tournament_size},",
                f"            elite_count={settings.elite_count},",
                f"            seed={settings.seed},",
                "        )",
            ]
        )
        + "\n"
    )
    shim_path = components_dir / "studio_genetic_database.py"
    shim_path.write_text(shim, encoding="utf-8")

    text = alpha_evolve_source.read_text(encoding="utf-8")
    newline = "\n"
    import_anchor = "from components import prompting" + newline
    if text.count(import_anchor) != 1:
        raise SystemExit("Unsupported upstream AlphaEvolve imports; genetic adapter was not installed.")
    text = text.replace(
        import_anchor,
        import_anchor + "from components import studio_genetic_database" + newline,
        1,
    )

    database_registry = "\n".join(
        [
            "_DATABASES = {",
            "    configuration.DatabaseType.GREEDY: evolution_database.GreedyDatabase,",
            "    configuration.DatabaseType.GREEDY_AND_ISLANDS: (",
            "        evolution_database.GreedyAndIslandsDatabase",
            "    ),",
            "}",
        ]
    )
    genetic_registry = "\n".join(
        [
            "_DATABASES = {",
            "    configuration.DatabaseType.GREEDY: studio_genetic_database.GeneticPopulationDatabase,",
            "    configuration.DatabaseType.GREEDY_AND_ISLANDS: studio_genetic_database.GeneticPopulationDatabase,",
            "}",
        ]
    )
    if text.count(database_registry) != 1:
        raise SystemExit("Unsupported upstream database registry; genetic adapter was not installed.")
    text = text.replace(database_registry, genetic_registry, 1)

    prompt_anchor = "\n".join(
        [
            "    prompt = prompt_sampler.sample_prompt(",
            "        problem_description,",
            "        root_individual,",
            "        previous_individuals,",
            "    )",
        ]
    )
    genetic_prompt = (
        "\n\nStudio genetic candidate search is enabled. Treat the selected root "
        "program as the primary parent and the other selected population members "
        "as alternate parents. Produce an offspring by retaining useful behavior "
        "from strong parents while introducing a deliberate variation in the "
        "evolve block. Keep the required diff format and follow the task contract."
    )
    prompt_statement = "    prompt += " + repr(genetic_prompt)
    if text.count(prompt_anchor) != 1:
        raise SystemExit("Unsupported upstream prompt path; genetic operator note was not installed.")
    text = text.replace(prompt_anchor, prompt_anchor + newline + prompt_statement, 1)
    try:
        compile(text, str(alpha_evolve_source), "exec")
        compile(shim, str(shim_path), "exec")
    except SyntaxError as exc:
        raise SystemExit(f"Studio genetic candidate-search adapter did not compile: {exc}") from exc
    alpha_evolve_source.write_text(text, encoding="utf-8")


def validate_run_authorization(
    *,
    dry_run: bool,
    eval_only: bool,
    allow_paid_model_calls: bool,
    api_key: str | None,
    api_key_env: str = "GEMINI_API_KEY",
    provider: str = "gemini",
) -> None:
    """Fail closed unless a live model run has explicit per-invocation consent."""
    if dry_run and eval_only:
        raise SystemExit("--dry-run and --eval-only cannot be combined.")
    if dry_run or eval_only:
        return
    if not allow_paid_model_calls:
        raise SystemExit("Live model runs require --allow-paid-model-calls; this is not a spending cap.")
    if not api_key:
        if provider == "gemini":
            raise SystemExit("GEMINI_API_KEY is absent from the environment.")
        raise SystemExit(
            f"{api_key_env} is absent from the environment (provider '{provider}'; set it or pass --api-key-env NAME)."
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("task", type=Path, help="Task directory containing program.py and task.yaml")
    parser.add_argument(
        "--repo",
        type=Path,
        required=True,
        help="Path to a separate clone of the official AlphaEvolve repository (not included).",
    )
    parser.add_argument("--budget", type=int, default=None, help="Override task.yaml num_llm_calls (1–500)")
    parser.add_argument(
        "--provider",
        default="gemini",
        help="Model provider: gemini (default), openai, generic-openai, anthropic, custom",
    )
    parser.add_argument(
        "--model",
        default=None,
        help="Model slug for the selected provider (default: the provider's documented default)",
    )
    parser.add_argument(
        "--base-url",
        default=None,
        help="HTTPS base URL for an OpenAI-compatible/Anthropic endpoint; loopback only with --provider custom",
    )
    parser.add_argument(
        "--api-key-env",
        default=None,
        help="Name of the environment variable holding the provider key (never the key itself; default: the provider's documented variable)",
    )
    parser.add_argument("--eval-timeout", type=int, default=2000, help="Per-candidate Docker timeout in seconds")
    parser.add_argument("--eval-memory", default="512m", help="Docker memory limit, for example 512m or 4g")
    parser.add_argument("--timeout", type=int, default=14400, help="Whole-run wall-clock limit in seconds")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument(
        "--eval-only", action="store_true", help="Evaluate the seed only (blocked until readiness gates pass)"
    )
    parser.add_argument(
        "--trusted-scoring",
        dest="scoring_mode",
        choices=("off", "report", "enforce"),
        default=None,
        help=(
            "Controller-side rescoring of candidate DATA. 'report' scores the candidate in "
            "isolation and logs the controller result; 'enforce' additionally refuses to "
            "continue when the controller cannot score the candidate (infeasible solution "
            "or failed sandbox). Before the run there is no in-container claim to compare; "
            "during the run a guard recomputes the controller score for the seed and for "
            "every candidate and compares it with the evaluator's claim. 'off' disables both. "
            "Default: 'enforce', except for a dry run, which runs no candidate code unless "
            "this option is given."
        ),
    )
    parser.add_argument(
        "--request-context",
        type=Path,
        help="Optional additional-context text file; program, evaluator and task.yaml are never rewritten by compaction.",
    )
    parser.add_argument(
        "--compact-request-context",
        action="store_true",
        help="Use an exact-duplicate-only preview of the additional context; original remains the default fallback.",
    )
    parser.add_argument(
        "--allow-paid-model-calls",
        action="store_true",
        help="Explicitly authorize potential API charges for this live run; no spend cap is enforced.",
    )
    args = parser.parse_args()
    scoring_mode = resolve_scoring_mode(args.scoring_mode, dry_run=args.dry_run)
    try:
        provider = provider_from_namespace(args)
    except ProviderConfigError as exc:
        raise SystemExit(f"Provider configuration rejected: {exc}") from exc
    # ProviderConfig fills both in and validates them; the fallbacks only keep
    # the types honest for a hand-built config object.
    api_key_env = provider.api_key_env or ""
    model = provider.model or ""
    validate_run_authorization(
        dry_run=args.dry_run,
        eval_only=args.eval_only,
        allow_paid_model_calls=args.allow_paid_model_calls,
        api_key=os.environ.get(api_key_env),
        api_key_env=api_key_env,
        provider=provider.provider,
    )

    api_key: str | None = None
    if not args.dry_run and not args.eval_only:
        api_key = os.environ.get(api_key_env)
    task = args.task.expanduser().resolve()
    program = task / "program.py"
    config = task / "task.yaml"
    repo = args.repo.expanduser().resolve()
    validate_candidate_execution_readiness(dry_run=args.dry_run, repo=repo)
    official_src = repo / "src"
    if not program.is_file() or not config.is_file():
        raise SystemExit(f"Task must contain program.py and task.yaml: {task}")
    if not (official_src / "run.py").is_file():
        raise SystemExit(f"Official AlphaEvolve src/run.py not found under {repo}")
    try:
        from studio import _load_yaml

        task_mapping = _load_yaml(config)
        search_config = parse_studio_search(task_mapping)
    except (RuntimeError, ValueError) as exc:
        raise SystemExit(f"Invalid task configuration: {exc}") from exc
    if args.budget is not None and not 1 <= args.budget <= 500:
        raise SystemExit("--budget must be between 1 and 500.")
    if args.eval_timeout < 1 or args.timeout < 1:
        raise SystemExit("Timeouts must be positive.")
    if not re.fullmatch(r"[A-Za-z0-9._:/@-]+", model):
        raise SystemExit("--model contains invalid characters.")
    if not re.fullmatch(r"\d+(?:\.\d+)?[kmgKMG]", args.eval_memory):
        raise SystemExit("--eval-memory must look like 512m or 4g.")
    if args.compact_request_context and args.request_context is None:
        raise SystemExit("--compact-request-context requires --request-context PATH.")

    selected_request_context: str | None = None
    if args.request_context is not None:
        context_path = args.request_context.expanduser().resolve()
        protected_paths = {program.resolve(), config.resolve()}
        requirements_candidate = task / "requirements.txt"
        if requirements_candidate.exists():
            protected_paths.add(requirements_candidate.resolve())
        if context_path in protected_paths:
            raise SystemExit(
                "Request context must be a separate file; program.py, task.yaml, and requirements.txt are protected."
            )
        if not context_path.is_file():
            raise SystemExit(f"Request context file does not exist: {context_path}")
        try:
            context_text = context_path.read_text(encoding="utf-8")
        except (OSError, UnicodeError) as exc:
            raise SystemExit(f"Could not read request context: {exc}") from exc
        if len(context_text.encode("utf-8")) > MAX_FIELD_BYTES:
            raise SystemExit(f"Request context exceeds the {MAX_FIELD_BYTES}-byte limit.")
        if args.compact_request_context:
            selected_request_context, removed_context_blocks = compact_context(context_text)
        else:
            selected_request_context, removed_context_blocks = context_text, []
        before_bytes = len(context_text.encode("utf-8"))
        after_bytes = len(selected_request_context.encode("utf-8"))
        print(
            "Additional context only: "
            f"{(before_bytes + 3) // 4} -> {(after_bytes + 3) // 4} estimated tokens; "
            f"{len(removed_context_blocks)} exact duplicate block(s) removed; "
            "task.yaml, program.py, evaluator code and original context file are unchanged.",
            file=sys.stderr,
        )
        if not args.compact_request_context:
            print("Using original request context (safe fallback).", file=sys.stderr)

    if not args.dry_run and shutil.which("docker") is None:
        raise SystemExit("Docker is required but is not available on PATH.")

    validate_program(program)
    print(f"Task files pass static validation: {task.name}.", file=sys.stderr)

    trusted_report: dict | None = None
    if scoring_mode != "off":
        trusted_report = _run_trusted_scoring(
            task=task,
            program=program,
            task_name=task.name,
            mode=scoring_mode,
            dry_run=args.dry_run,
        )
    elif args.dry_run and args.scoring_mode is None:
        print(
            "Trusted scoring skipped for a dry run; pass --trusted-scoring report or enforce to score "
            "the seed program inside the isolation sandbox.",
            file=sys.stderr,
        )

    divergence_report = (
        Path(os.environ["STUDIO_DIVERGENCE_REPORT"]).expanduser()
        if os.environ.get("STUDIO_DIVERGENCE_REPORT")
        else task / "runs" / "latest_divergence.jsonl"
    )
    if scoring_mode != "off" and not args.dry_run:
        # A report left by an earlier run must not be summarised as this one's.
        divergence_report.unlink(missing_ok=True)

    with tempfile.TemporaryDirectory(prefix="alphaevolve-task-") as temp_name:
        temp_src = Path(temp_name) / "src"
        shutil.copytree(official_src, temp_src)
        install_provider_adapter(temp_src / "components" / "llm_client.py", provider)
        patch_evaluator(temp_src / "alpha_evolve.py", args.eval_timeout, args.eval_memory)
        patch_result_parser(temp_src / "components" / "evaluator_client.py")
        if scoring_mode != "off":
            patch_divergence_guard(
                temp_src / "components" / "evaluator_client.py",
                mode=scoring_mode,
                task=task,
                task_name=task.name,
                report=divergence_report,
                timeout=args.eval_timeout,
                memory=args.eval_memory,
            )
        if (
            not args.eval_only
            and search_config is not None
            and search_config.candidate_search is not None
            and search_config.candidate_search.method == "genetic"
        ):
            patch_genetic_candidate_search(
                temp_src / "alpha_evolve.py",
                temp_src / "components",
                search_config.candidate_search,
            )
        if selected_request_context and not args.eval_only:
            (temp_src / "studio_request_context.txt").write_text(selected_request_context, encoding="utf-8")
            patch_request_context(temp_src / "alpha_evolve.py")
        shutil.copy2(program, temp_src / "program.py")
        shutil.copy2(config, temp_src / "task.yaml")
        if args.budget is not None:
            patch_budget(temp_src / "task.yaml", args.budget)
        task_requirements = task / "requirements.txt"
        if task_requirements.is_file():
            shutil.copy2(task_requirements, temp_src / "requirements.txt")

        # Child-process environment: every provider/database credential is
        # removed by the single-source aspect rule, then only the selected
        # provider's non-secret selection variables (and, for a live run, the
        # one resolved key under STUDIO_MODEL_API_KEY) are re-added.
        environment = studio_aspects.scrub_environment(os.environ)
        environment.update(provider.environment_overrides(api_key))
        environment["PYTHONPATH"] = str(temp_src) + (
            os.pathsep + environment["PYTHONPATH"] if environment.get("PYTHONPATH") else ""
        )
        if args.eval_only:
            sys.path.insert(0, str(temp_src))
            from components.evaluator_client import DockerEvaluator

            requirements = task_requirements if task_requirements.is_file() else temp_src / "requirements.txt"
            if not requirements.is_file():
                requirements.write_text("# No third-party dependencies.\n", encoding="utf-8")
            evaluator = DockerEvaluator(
                timeout_seconds=args.eval_timeout,
                mem_limit=args.eval_memory,
                requirements_path=str(requirements),
            )
            rejection = getattr(DockerEvaluator, "StudioDivergenceRejection", None)
            try:
                scores, artifacts = evaluator.run(program.read_text(encoding="utf-8"))
            except Exception as exc:
                if rejection is None or not isinstance(exc, rejection):
                    raise
                raise SystemExit(f"Trusted scoring ({scoring_mode}): {exc}; see {divergence_report}") from exc
            print(json.dumps({"scores_to_maximize": scores, "output_artifacts": artifacts}, indent=2))
            return

        command = [sys.executable, str(temp_src / "run.py"), "--problem_config", str(temp_src / "task.yaml")]
        if args.dry_run:
            print(dry_run_summary(trusted_report))
            budget_label = str(args.budget) if args.budget is not None else "task.yaml default"
            print(
                f"Model: {provider.model}; Provider: {provider.provider} ({provider.kind}); "
                f"LLM call budget: {budget_label}; evaluator timeout: {args.eval_timeout}s; "
                f"memory: {args.eval_memory}"
            )
            print(
                f"Adapter: components/llm_client.py -> {provider.runner_module_name}; "
                f"key variable: {provider.api_key_env} (name only; no key is read in dry-run)."
            )
            if search_config and search_config.candidate_search:
                candidate = search_config.candidate_search
                if candidate.method == "genetic":
                    print(
                        "Candidate population: genetic tournament selection "
                        f"(population={candidate.population_size}, tournament={candidate.tournament_size}, "
                        f"elites={candidate.elite_count}, seed={candidate.seed})."
                    )
                else:
                    print("Candidate population: upstream database (unchanged).")
            if search_config and search_config.solver:
                solver = search_config.solver
                if solver.method == "qaoa":
                    backend = "local classical statevector simulation"
                elif solver.method == "hybrid":
                    backend = "local classical statevector simulation + genetic search"
                else:
                    backend = "classical genetic search"
                print(
                    f"Configured task solver: {solver.method} via {backend}; "
                    f"run it separately with 'python3 studio.py solve {task}'."
                )
            return

        runs = task / "runs"
        runs.mkdir(exist_ok=True)
        log_path = runs / "latest_run.log"
        print(f"Run log: {log_path}", file=sys.stderr)
        with log_path.open("w", encoding="utf-8") as log_file:
            try:
                completed = subprocess.run(
                    command,
                    cwd=temp_src,
                    env=environment,
                    check=False,
                    stdout=log_file,
                    stderr=subprocess.STDOUT,
                    timeout=args.timeout,
                )
            except KeyboardInterrupt:
                raise SystemExit(130)
            except subprocess.TimeoutExpired:
                print(f"Run exceeded {args.timeout}s; inspect {log_path}", file=sys.stderr)
                raise SystemExit(124)
        if scoring_mode != "off":
            summary = summarise_divergence_report(divergence_report)
            if summary is not None:
                compared, rejected = summary
                print(
                    f"Trusted scoring: {compared} in-container claim(s) compared with the "
                    f"controller score, {rejected} rejected; {divergence_report}",
                    file=sys.stderr,
                )
                if rejected and scoring_mode == "enforce" and completed.returncode == 0:
                    raise SystemExit(3)
        raise SystemExit(completed.returncode)


if __name__ == "__main__":
    main()
