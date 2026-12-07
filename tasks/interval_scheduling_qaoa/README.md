# Interval scheduling: genetic candidates + QAOA solver

This task exercises both per-task integrations:

- The terminal AlphaEvolve run uses a Studio genetic candidate population with tournament parent selection and elitist replacement. AlphaEvolve's existing LLM diff step remains the offspring operator, and its configured evaluator remains the scoring path.
- `python3 studio.py solve tasks/interval_scheduling_qaoa` optimizes the eight-job QUBO using p=1 QAOA on Studio's local statevector simulator. The simulator is classical CPU code; it does not access quantum hardware.

The QUBO maps job rewards to linear terms and assigns a penalty of 10 to each overlapping pair. Variables `A` through `H` correspond to job indices 0 through 7. Since the largest single job reward is 9, every optimal QUBO assignment is conflict-free and its objective equals the scheduling reward. The protected task evaluator uses the same eight intervals and compares candidate reward with an exact dynamic-programming reference.

The solver also reports an exact classical QUBO reference for this small instance. That reference is for checking the integration, not evidence that QAOA is faster or better than classical optimization. QAOA samples may not include the optimum; inspect the reported objective and counts.

Run local, offline checks:

```bash
python3 studio.py validate tasks/interval_scheduling_qaoa
python3 studio.py solve tasks/interval_scheduling_qaoa
python3 studio.py solve tasks/interval_scheduling_qaoa --json
```

The `solve` command reads YAML and optimizes the declared QUBO. It does not execute `program.py`, contact a model provider, or submit a QPU job. Normal candidate runs remain gated on trusted scoring and adversarial isolation; any future live model run remains terminal-only, hidden-key, and explicitly consented per run.
