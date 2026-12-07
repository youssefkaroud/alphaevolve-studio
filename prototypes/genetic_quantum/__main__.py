"""Command-line demos for the offline genetic/quantum prototype."""

from __future__ import annotations

import argparse
import json

from .neuroevolution import LAYERS, PARAMETER_COUNT, EvolutionConfig, run_evolution
from .quantum import MaxCutGraph, QAOAParameters, StatevectorSimulator, evaluate_qaoa


def _neuroevolve(args: argparse.Namespace) -> int:
    config = EvolutionConfig(
        population_size=args.population,
        generations=args.generations,
        target_mean_squared_error=args.target_loss,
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
                "mean_squared_error": result.mean_squared_error,
                "correct_examples": result.correct_examples,
                "examples": 4,
                "target_loss": config.target_mean_squared_error,
            },
            indent=2,
            sort_keys=True,
        )
    )
    return 0 if result.correct_examples == 4 else 1


def _qaoa_demo(args: argparse.Namespace) -> int:
    # A three-node triangle is small enough for exact local statevector
    # simulation. The simulator remains a classical program, not a QPU.
    graph = MaxCutGraph(num_nodes=3, edges=((0, 1), (1, 2), (0, 2)))
    params = QAOAParameters(gammas=(args.gamma,), betas=(args.beta,))
    result = evaluate_qaoa(
        StatevectorSimulator(), graph, params, shots=args.shots, seed=args.seed
    )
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
    neuro_parser.set_defaults(handler=_neuroevolve)

    qaoa_parser = subparsers.add_parser("qaoa-demo", help="run a local statevector QAOA simulation")
    qaoa_parser.add_argument("--seed", type=int, default=7)
    qaoa_parser.add_argument("--shots", type=int, default=2048)
    qaoa_parser.add_argument("--gamma", type=float, default=0.8)
    qaoa_parser.add_argument("--beta", type=float, default=0.5)
    qaoa_parser.set_defaults(handler=_qaoa_demo)

    args = parser.parse_args()
    try:
        return args.handler(args)
    except (ValueError, ArithmeticError) as exc:
        parser.error(str(exc))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
