# Genetic and QAOA search integration

**Scope:** task-configurable local algorithms in AlphaEvolve Studio. This describes software integration, not a performance or quantum-advantage result.

## Candidate-population path

A task may set `studio_search.candidate_search.method: genetic`. The terminal runner then installs a Studio database adapter into a **temporary copy** of the separate upstream AlphaEvolve source tree. The adapter:

1. Stores scored program candidates in a bounded population.
2. Selects distinct parents by fitness tournaments, preserving configured elites and using tournaments for the remaining survivor slots.
3. Returns the selected root and alternate parents through the upstream database interface.
4. Adds an explicit offspring instruction to the existing prompt path. AlphaEvolve's LLM diff operation remains the variation/recombination operator; Studio does not splice or mutate Python source with an AST-level genetic operator.
5. Registers offspring only after the existing evaluator returns scores.

The adapter is version-sensitive by design: its initial hooks were inspected against the [upstream AlphaEvolve snapshot at `c426949`](https://github.com/google-deepmind/alphaevolve/tree/c42694909d50f92cb01c2d50916f022b1c7e74d1). If import, registry, or prompt hooks change, the patch fails closed. Only the temporary checkout is changed. Candidate code still passes through the existing trusted-scoring and isolation readiness gates. The population logic has unit coverage, and the patch has been exercised in a dry run against a live upstream checkout at `c426949`. It has not been used for candidate evaluation: this host has no Docker, so candidate execution stays blocked.

## Discrete solver path

A task may configure `studio_search.solver` with a binary quadratic maximization objective:

\[
\max_{x_i\in\{0,1\}} \left(\sum_i a_i x_i + \sum_{i<j} b_{ij}x_ix_j\right).
\]

`python3 studio.py solve TASK` reads that declaration and runs one of three local methods:

- `genetic`: a seeded memetic genetic algorithm with tournament parent selection, one-point crossover, bit mutation, elitist retention, a first-improvement descent on every candidate, and a final exact re-optimization of small blocks of variables.
- `qaoa`: a p=1 QAOA parameter-grid search and finite-shot sampling using Studio's local statevector simulator.
- `hybrid`: both methods, returning the best sampled/evolved assignment.

The QAOA implementation is a **classical statevector simulation on CPU**, bounded to 20 variables and to 500,000,000 steps per parameter search (state distributions x assignments x variables). It is not a QPU adapter. The parameter sweep is finite and not a generally convergent optimizer. The QUBO encodes whatever constraints the task author supplies; penalty weights and solution feasibility must be checked against the task contract. Genetic QUBO search supports up to 5000 variables. Studio reports an exhaustive classical reference automatically through 16 variables; that reference is for small-instance checking, not a scalable baseline.

The local `solve` command reads YAML only. It does not import or execute `program.py`, make model/provider calls, or contact quantum hardware. It is separate from the upstream model-driven run path and does not bypass candidate-execution readiness checks.

## Integration fixture and limits

[`tasks/interval_scheduling_qaoa/`](../tasks/interval_scheduling_qaoa/) sets both paths for one eight-job weighted interval-scheduling instance. Its QUBO gives positive job rewards and a penalty of 10 for each overlapping pair; the largest job reward is 9, so an optimum cannot contain a conflict. An exact dynamic-programming reference in the task evaluator and an exact small-QUBO baseline make this fixture checkable.

The task is an integration fixture, not a matched study of genetic search versus QAOA or a general benchmark. QAOA's measured best sample may be suboptimal, and the exact classical solver can be simpler and faster at this size. No hardware execution, speedup, scaling advantage, or quantum advantage has been demonstrated.

## Safety and research practice

- Preserve task constraints and scoring outside candidate-controlled code; do not use a candidate's self-reported score as trusted evidence.
- Keep model-driven runs on the terminal wrapper with hidden-key handling and explicit per-run paid-call consent.
- Candidate execution stays blocked until every readiness gate passes: trusted scoring and adversarial isolation are approved, and the host still needs Docker and a separate AlphaEvolve checkout.
- Record task/config version, seed, method, and resource settings when comparing algorithms.
- For future comparisons, use paired seeds, equal objective-evaluation budgets, strong classical baselines, feasibility checks, and report failures and variance.
- Any future QPU support requires a distinct opt-in, provider review, data review, cost limit, cancellation path, and hardware-versus-simulator reporting.

## References

- [AlphaEvolve paper](https://arxiv.org/abs/2506.13131) — evolutionary program search.
- [Deep Neuroevolution](https://arxiv.org/abs/1712.06567) — genetic optimization of neural-network weights in selected tasks.
- [Regularized Evolution](https://arxiv.org/abs/1802.01548) — neural architecture search.
- [QAOA](https://arxiv.org/abs/1411.4028) — hybrid quantum-classical optimization.
- [Variational Quantum Algorithms review](https://www.nature.com/articles/s42254-021-00348-9) — open trainability and efficiency challenges.
