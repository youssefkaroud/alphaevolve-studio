"""Command-line demos for the offline genetic/quantum prototype."""

from __future__ import annotations

import argparse
import json
import statistics

from .neuroevolution import LAYERS, PARAMETER_COUNT, EvolutionConfig, run_evolution
from .quantum import (
    MaxCutGraph,
    QAOAParameters,
    StatevectorSimulator,
    evaluate_qaoa,
    exact_max_cut,
    grid_search_qaoa_p1,
)


def _neuroevolve(args: argparse.Namespace) -> int:
    config = EvolutionConfig(
        population_size=args.population,
        generations=args.generations,
        target_mean_squared_error=args.target_loss,
        stagnation_patience=args.stagnation_patience,
        restart_fraction=args.restart_fraction,
    )
    result = run_evolution(seed=args.seed, config=config)
    print(
        json.dumps(
            {
                "demo": "deep-neuroevolution-xor",
                "execution": "local-classical",
                "seed": result.seed,
                "architecture": [list(layer) for layer in LAYERS],
                "parameter_count": PARAMETER_COUNT,
                "generations": result.generations,
                "evaluations": result.evaluations,
                "mean_squared_error": result.mean_squared_error,
                "correct_examples": result.correct_examples,
                "examples": 4,
                "target_loss": config.target_mean_squared_error,
                "stagnation_restart_generations": list(result.stagnation_restart_generations),
                "mutation_strategy": (
                    "annealed-with-experimental-plateau-restarts"
                    if config.stagnation_patience
                    else "annealed-baseline"
                ),
                "generalization_claimed": False,
            },
            indent=2,
            sort_keys=True,
        )
    )
    return 0 if result.correct_examples == 4 else 1


def _neuro_benchmark(args: argparse.Namespace) -> int:
    if args.runs < 1:
        raise ValueError("runs must be at least 1")
    if args.stagnation_patience < 1:
        raise ValueError("stagnation-patience must be at least 1 for this comparison")

    baseline_results = []
    restart_results = []
    run_details = []
    for run_index in range(args.runs):
        seed = args.seed + run_index
        shared = {
            "population_size": args.population,
            "generations": args.generations,
            # Disable early stopping so both methods receive the same evaluation
            # budget for every paired seed.
            "target_mean_squared_error": 0.0,
            "stop_on_target": False,
        }
        baseline = run_evolution(seed=seed, config=EvolutionConfig(**shared))
        with_restarts = run_evolution(
            seed=seed,
            config=EvolutionConfig(
                **shared,
                stagnation_patience=args.stagnation_patience,
                restart_fraction=args.restart_fraction,
            ),
        )
        baseline_results.append(baseline)
        restart_results.append(with_restarts)
        run_details.append(
            {
                "seed": seed,
                "annealed_baseline": {
                    "mean_squared_error": baseline.mean_squared_error,
                    "correct_examples": baseline.correct_examples,
                    "evaluations": baseline.evaluations,
                },
                "plateau_restart_experiment": {
                    "mean_squared_error": with_restarts.mean_squared_error,
                    "correct_examples": with_restarts.correct_examples,
                    "evaluations": with_restarts.evaluations,
                    "restart_generations": list(with_restarts.stagnation_restart_generations),
                },
            }
        )

    def summarize(results):
        losses = [result.mean_squared_error for result in results]
        return {
            "runs": len(results),
            "mean_mse": statistics.fmean(losses),
            "median_mse": statistics.median(losses),
            "all_four_xor_labels_correct": sum(result.correct_examples == 4 for result in results),
            "mean_evaluations": statistics.fmean(result.evaluations for result in results),
            "total_restarts": sum(len(result.stagnation_restart_generations) for result in results),
        }

    print(
        json.dumps(
            {
                "benchmark": "xor-genetic-plateau-restart-paired-seeds",
                "execution": "local-classical",
                "same_seed_pairs": True,
                "evaluations_per_run": args.population * args.generations,
                "methods": {
                    "annealed_baseline": "tournament selection, uniform crossover, annealed Gaussian mutation",
                    "plateau_restart_experiment": "baseline plus bounded random immigrants and a temporary mutation-scale increase after stagnation",
                },
                "summary": {
                    "annealed_baseline": summarize(baseline_results),
                    "plateau_restart_experiment": summarize(restart_results),
                },
                "runs": run_details,
                "limitations": [
                    "four-point XOR toy only; no held-out set",
                    "paired seeds and equal evaluation counts do not establish general superiority",
                    "no model provider, network service, candidate execution, or quantum hardware is used",
                ],
            },
            indent=2,
            sort_keys=True,
        )
    )
    return 0


def _qaoa_demo(args: argparse.Namespace) -> int:
    # A three-node triangle is small enough for exact local statevector
    # simulation. The simulator remains a classical program, not a QPU.
    graph = MaxCutGraph(num_nodes=3, edges=((0, 1), (1, 2), (0, 2)))
    params = QAOAParameters(gammas=(args.gamma,), betas=(args.beta,))
    result = evaluate_qaoa(
        StatevectorSimulator(), graph, params, shots=args.shots, seed=args.seed
    )
    classical_optimum = exact_max_cut(graph)
    print(
        json.dumps(
            {
                "demo": "qaoa-maxcut",
                "execution": "classical-statevector-simulation-not-qpu",
                "backend": result.backend_name,
                "graph": {"nodes": graph.num_nodes, "edges": [list(e) for e in graph.edges]},
                "parameters": {"gammas": list(params.gammas), "betas": list(params.betas)},
                "shots": result.shots,
                "exact_mean_cut": result.exact_mean_cut,
                "sampled_mean_cut": result.sampled_mean_cut,
                "classical_exact_max_cut": classical_optimum.optimal_value,
                "exact_expectation_gap_to_classical_optimum": (
                    classical_optimum.optimal_value - (result.exact_mean_cut or 0.0)
                ),
                "counts": dict(sorted(result.counts.items())),
                "hardware_job_id": result.job_id,
                "quantum_advantage_claimed": False,
            },
            indent=2,
            sort_keys=True,
        )
    )
    return 0


def _qaoa_sweep(args: argparse.Namespace) -> int:
    # Small triangle only: exact classical optimum and finite p=1 angle search
    # make the local demo reproducible and easy to inspect.
    graph = MaxCutGraph(num_nodes=3, edges=((0, 1), (1, 2), (0, 2)))
    search = grid_search_qaoa_p1(graph, grid_size=args.grid_size)
    result = evaluate_qaoa(
        StatevectorSimulator(),
        graph,
        search.parameters,
        shots=args.shots,
        seed=args.seed,
    )
    classical_optimum = exact_max_cut(graph)
    exact_expectation = search.exact_mean_cut
    print(
        json.dumps(
            {
                "demo": "qaoa-p1-grid-sweep-maxcut",
                "execution": "classical-statevector-simulation-not-qpu",
                "backend": "local-statevector",
                "graph": {"nodes": graph.num_nodes, "edges": [list(e) for e in graph.edges]},
                "search": {
                    "grid_size_per_angle": search.grid_size,
                    "parameter_evaluations": search.evaluations,
                    "parameters": {
                        "gammas": list(search.parameters.gammas),
                        "betas": list(search.parameters.betas),
                    },
                },
                "shots_at_selected_parameters": result.shots,
                "exact_mean_cut": exact_expectation,
                "sampled_mean_cut": result.sampled_mean_cut,
                "classical_exact_max_cut": classical_optimum.optimal_value,
                "exact_expectation_gap_to_classical_optimum": (
                    classical_optimum.optimal_value - exact_expectation
                ),
                "counts": dict(sorted(result.counts.items())),
                "hardware_job_id": result.job_id,
                "quantum_advantage_claimed": False,
            },
            indent=2,
            sort_keys=True,
        )
    )
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Offline neuroevolution and quantum-backend seam demonstrations."
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    neuro_parser = subparsers.add_parser("neuroevolve", help="evolve a tiny 2-4-4-1 MLP on XOR")
    neuro_parser.add_argument("--seed", type=int, default=7)
    neuro_parser.add_argument("--population", type=int, default=64)
    neuro_parser.add_argument("--generations", type=int, default=100)
    neuro_parser.add_argument("--target-loss", type=float, default=0.01)
    neuro_parser.add_argument("--stagnation-patience", type=int, default=0)
    neuro_parser.add_argument("--restart-fraction", type=float, default=0.15)
    neuro_parser.set_defaults(handler=_neuroevolve)

    benchmark_parser = subparsers.add_parser(
        "neuro-benchmark",
        help="compare annealed GA and plateau-restart GA over paired XOR seeds",
    )
    benchmark_parser.add_argument("--seed", type=int, default=7)
    benchmark_parser.add_argument("--runs", type=int, default=5)
    benchmark_parser.add_argument("--population", type=int, default=64)
    benchmark_parser.add_argument("--generations", type=int, default=100)
    benchmark_parser.add_argument("--stagnation-patience", type=int, default=12)
    benchmark_parser.add_argument("--restart-fraction", type=float, default=0.15)
    benchmark_parser.set_defaults(handler=_neuro_benchmark)

    qaoa_parser = subparsers.add_parser("qaoa-demo", help="run a local statevector QAOA simulation")
    qaoa_parser.add_argument("--seed", type=int, default=7)
    qaoa_parser.add_argument("--shots", type=int, default=2048)
    qaoa_parser.add_argument("--gamma", type=float, default=0.8)
    qaoa_parser.add_argument("--beta", type=float, default=0.5)
    qaoa_parser.set_defaults(handler=_qaoa_demo)

    sweep_parser = subparsers.add_parser(
        "qaoa-sweep", help="grid-search p=1 angles locally against exact Max-Cut"
    )
    sweep_parser.add_argument("--seed", type=int, default=7)
    sweep_parser.add_argument("--shots", type=int, default=2048)
    sweep_parser.add_argument("--grid-size", type=int, default=16)
    sweep_parser.set_defaults(handler=_qaoa_sweep)

    args = parser.parse_args()
    try:
        return args.handler(args)
    except (ValueError, ArithmeticError) as exc:
        parser.error(str(exc))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
