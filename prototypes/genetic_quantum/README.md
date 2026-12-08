# Genetic and QAOA demos

These standard-library experiments remain standalone and are not the algorithms used by Studio's task-configurable QUBO solver or genetic candidate database. They run locally and have no provider, network, or hardware integration. See the [integration notes](../../docs/quantum-genetic-architecture-brief.md) for the task workflow.

## Genetic search

The demo evolves 37 weights and biases in a `2-4-4-1` tanh network on the four XOR examples. `neuro-benchmark` compares the baseline with an optional plateau-restart variant using paired seeds and equal evaluation budgets. The restart results are mixed; this is a toy experiment, not evidence of general learning or improvement.

```bash
python3 -m prototypes.genetic_quantum neuroevolve --seed 7
python3 -m prototypes.genetic_quantum neuroevolve --seed 7 --stagnation-patience 12
python3 -m prototypes.genetic_quantum neuro-benchmark \
  --seed 1 --runs 20 --population 32 --generations 20 --stagnation-patience 3
```

## QAOA

The package includes a provider-neutral backend interface and a classical statevector simulator for graphs up to 12 nodes. `qaoa-sweep` searches p=1 angles on a bounded grid and compares the result with an exact classical Max-Cut baseline. No QPU adapter or hardware execution is included.

```bash
python3 -m prototypes.genetic_quantum qaoa-demo --seed 7 --shots 2048
python3 -m prototypes.genetic_quantum qaoa-sweep --seed 7 --shots 256 --grid-size 12
```

All scores are recomputed from the toy task or measured bitstrings. The simulator is classical CPU code. See [`docs/project-status.md`](../../docs/project-status.md) for current results and [`docs/quantum-genetic-architecture-brief.md`](../../docs/quantum-genetic-architecture-brief.md) for the integrated workflow and its limits.
