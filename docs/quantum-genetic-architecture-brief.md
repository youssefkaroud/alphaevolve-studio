# Architecture brief: deep evolutionary search with genuine quantum-classical integration

**Status:** internal research/design memo — not a product claim or implementation approval  
**Research checked:** 2026-12-06  
**Spend/execution boundary:** no model/API calls, no cloud quantum jobs, no QPU access, and no provider credentials were used. The local prototype is standard-library-only.

## Executive recommendation

Build the search/control plane as a **classical, task-first system**. Treat deep genetic AI as a set of explicit evolutionary search methods over code, architectures, compact modules, and—where justified—small parameter vectors. Treat quantum computing as a **real but optional coprocessor interface**, not as a substitute for the language model or normal Studio operation.

The first credible quantum track is task-specific: evolve or optimize a circuit-generating program, or send a well-defined small combinatorial/quantum-physics subproblem to a separately authorized quantum backend. Keep the exact objective, candidate validation, and result interpretation in a trusted classical controller. A backend returns samples and execution metadata; it does not get to declare its own score.

The recommended near-term split is:

- **Classical control plane:** task definition, search policy, population store, candidate provenance, classical baselines, trusted scoring, reporting, and human promotion.
- **Evolutionary search:** code/program search first; neural architecture and compact-module search second; full dense foundation-model weight evolution is not an initial target.
- **Quantum adapter:** disabled by default and task-specific. It supports local simulation for development and a future genuine hardware adapter only after separate per-run authorization, cost controls, and benchmark approval.
- **LLM proposer:** optional and separately consent-gated. It is a candidate generator, not the evaluator or authority on candidate scores.

Do **not** claim quantum advantage from an interface, a simulator, a QAOA run, or a result that omits the classical-to-quantum encoding, compilation, queueing, shots, mitigation, and classical post-processing costs.

## What the research says

### AlphaEvolve: distinguish three different things

1. The [AlphaEvolve paper](https://arxiv.org/abs/2506.13131) describes an evolutionary coding agent: LLM-generated program changes are iteratively tested by one or more evaluators and promising programs are retained in a population/database. It is a useful architecture reference, not a permission to copy paper content or a guarantee that any evaluator is trustworthy.
2. The public [Google DeepMind GitHub repository](https://github.com/google-deepmind/alphaevolve) is a research companion/source tree. On the research date its [Releases page](https://github.com/google-deepmind/alphaevolve/releases) says there are no releases and its [tags page](https://github.com/google-deepmind/alphaevolve/tags) shows zero tags. That is distinct from a versioned GitHub software release.
3. The hosted service is a separate product status: Google Cloud announced [general availability on Google Cloud](https://cloud.google.com/blog/products/ai-machine-learning/alphaevolve-is-available-for-everyone) on 2026-07-09. Hosted-service availability is not a GitHub release and neither status implies endorsement of this independent Studio.

The most useful quantum precedent is *AI-for-quantum*, not “a quantum computer that runs the LLM.” In [the molecular OTOC study](https://arxiv.org/abs/2510.19550), AlphaEvolve evolved a **classical program that generates product-formula/Trotter circuits**. The resulting circuits were then used in a quantum simulation on Willow hardware. The paper reports that the search was evaluated against classically computed references and constrained by a gate budget. This is a concrete pattern for Studio: evolve the circuit-construction algorithm, verify it classically where possible, then execute a selected circuit on hardware under a separate approval. It is not evidence that quantum hardware accelerated AlphaEvolve’s language-model reasoning or that QAOA beats strong classical optimizers.

### Deep genetic AI: promising, but scope the representation

- [Such et al., “Deep Neuroevolution”](https://arxiv.org/abs/1712.06567) evolved neural-network weights with a gradient-free genetic algorithm for deep reinforcement-learning tasks, including networks with more than four million parameters. The paper demonstrates that direct parameter evolution can work in selected RL settings; it does **not** show evolution of foundation-model-scale language-model weights or general superiority over gradient training.
- [Real et al., “Regularized Evolution for Image Classifier Architecture Search”](https://arxiv.org/abs/1802.01548) is a useful reference for evolving model architectures with tournament selection and age-based population regularization. Its large-scale results also illustrate the substantial compute budget behind neural architecture search.
- A practical Studio genotype should initially be **structured and bounded**: program/AST or DSL edits, architecture graphs, hyperparameters, compact module/adapter deltas, or circuit-generation rules. Use gradient methods for dense differentiable weights where appropriate, and compare against that hybrid baseline. Avoid an unconstrained search over billions of full model parameters as the first “deep genetic” implementation.

### Genuine quantum-classical integration: possible, but evidence is task-specific

- [QAOA](https://arxiv.org/abs/1411.4028) is a genuine hybrid algorithm: a parameterized quantum circuit prepares and measures bitstrings; a classical loop selects parameters and scores outcomes. For a Max-Cut/QUBO-style task, the QPU can supply samples, but the trusted classical controller can recompute each sample’s objective exactly.
- Real execution is operationally different from local simulation. For example, [IBM’s QAOA documentation](https://quantum.cloud.ibm.com/docs/en/tutorials/quantum-approximate-optimization-algorithm) describes hardware execution, iterative classical feedback, shot-based estimation, sessions, and plan/access requirements. Do not submit jobs until the operator has separately approved the provider, task data, budget, shot count, and run.
- The [variational-algorithm review by Cerezo et al.](https://www.nature.com/articles/s42254-021-00348-9) identifies trainability, accuracy, and efficiency as open challenges. [McClean et al.](https://www.nature.com/articles/s41467-018-07090-4) establish barren-plateau results for broad classes of parameterized random circuits; this is a design warning, not proof that every structured circuit fails.
- A recent hybrid quantum-language-model submission is a useful cautionary case. The OpenReview record for [“Practical Hybrid Quantum Language Models with Observable Readout on Real Hardware”](https://openreview.net/forum?id=TY6JBucZ56) reports a rejected ICLR 2026 decision; the meta-review highlights a toy dataset, unclear scalability, and an unclear need for quantum circuits. That does not prove quantum language modeling is impossible. It does mean this Studio should not make QNLP its first quantum milestone or present feasibility demonstrations as evidence of utility.

**Conclusion:** design for genuine QPU execution, but pursue it as an optional, task-specific accelerator with an independently scored benchmark. Keep the main reasoning, candidate generation, and orchestration classical.

## Proposed architecture

```text
Task spec + trusted seed + explicit resource policy
                    |
                    v
      Search controller / population store
      - deterministic GA / neuroevolution
      - optional consent-gated LLM proposer
      - candidate lineage and artifact hashes
                    |
                    v
    Static checks -> isolated candidate execution
                    |
                    v
    Trusted task-specific scorer (classical)
       |                              |
       | classical baseline           | eligible quantum subproblem only
       |                              v
       |                  classical presolve / QUBO mapping
       |                              |
       |                     QAOA backend adapter
       |                  (simulator or explicitly approved QPU)
       |                              |
       +----> recompute objective from candidate output / measured samples
                                      |
                                      v
                   archive, report, human review/promotion
```

### 1. Search/control plane

- The task contract declares input schema, objective, hard constraints, hidden/holdout split, seed policy, time/compute/shot budget, and what data may leave the local environment.
- Every candidate has a stable ID and parent ID, canonical source/genotype, mutation/crossover record, random seed, source hash, and the exact task/evaluator/config hashes used for every score.
- Keep population/diversity data separate from candidate-writable artifacts. Retain a full lineage for reproducibility; do not silently replace a baseline or promote a candidate automatically.
- LLM proposal is an optional component behind the existing model-consent boundary. Provider calls are not part of the local prototype or this research phase.

### 2. Deep genetic search

Use more than one representation, but do not mix their scoring contracts:

| Search object | Initial representation | Appropriate early use | Guardrail |
|---|---|---|---|
| Program | Constrained source patch, AST, or task DSL | Heuristics, scheduling, kernels, circuit generators | Candidate output is data; evaluator/scorer is outside candidate code |
| Network structure | Typed architecture graph / module configuration | Small network architecture, activation, layer, and hyperparameter search | Match training and evaluation budgets against tuned classical baselines |
| Compact weights | Small vector, low-rank delta, or adapter | Small modules, robust control policies, selected meta-learning experiments | Avoid full foundation-model weights initially; track storage, lineage, and compute |
| Quantum circuit | Gate/ansatz or circuit-generator program | Hardware-aware circuit synthesis and product-formula search | Check validity, native gates, topology, depth, noise model, and gate budget |

For continuous weights, begin with a reproducible genetic algorithm (elitism, tournament selection, recombination, mutation) and test adaptive mutation/diversity. For architecture/program search, compare regularized evolution, random search, and at least one tuned non-evolutionary baseline. Use multi-objective reporting when performance, correctness, latency, memory, circuit depth, or cost trade off; do not hide these in one opaque score.

### 3. Quantum adapter contract

A backend adapter should expose an input problem/circuit and return **raw measured outcomes plus provenance**, for example:

```text
BackendResult {
  execution_kind: local_simulator | cloud_simulator | hardware
  provider, backend_id, job_id, submit/completion timestamps
  circuit_hash, compiled_circuit_hash, compiler/SDK versions
  shots, counts[bitstring], calibration/noise reference
  mitigation settings, estimated cost, actual cost if available
}
```

The trusted task scorer validates the schema and recomputes the objective from the returned bitstrings/counts. Do not trust a provider adapter or candidate program to supply an authoritative score. Record simulator and hardware runs as different result classes. The prototype implements only a local statevector simulator and the adapter interface; it has no real provider adapter.

Production requirements before adding a QPU adapter:

- hard-off default; no provider SDK/key/network path unless explicitly configured;
- a separate, per-run QPU authorization (not implied by model/API consent), with provider, backend, task/data, maximum shots, estimated spend, and a cancellation route stated before execution;
- a hardware compatibility check for connectivity, native gates, circuit depth, calibration age, job quotas, queue latency, and provider terms/data handling;
- raw counts and enough metadata to reproduce the classical score, plus uncertainty from finite shots and noise;
- an error path that fails closed and never silently substitutes a classical simulator result for hardware;
- explicit opt-in fallback behavior. Normal Studio dashboard/catalog/validation/scaffolding/test commands must continue to work with no provider installed.

### 4. Evaluator integrity is a hard dependency

The current runner's separator hardening is **not** an evaluator-integrity solution. The documented attack shows candidate code can shadow the wrapper's `print` and forge the score in the shared interpreter. A delimiter, random token, JSON schema, or Docker container alone does not make a candidate-authored score trustworthy. Before any evolutionary experiment whose reported result is meant to be trusted:

1. candidate code returns task output, not a score;
2. a task-specific trusted scorer recomputes every metric outside the candidate process;
3. the candidate cannot write/replace the scorer, hidden tests, or result channel;
4. exact schemas, constraints, non-finite values, timeouts, and resource limits fail closed;
5. adversarial tests run against the actual configured isolation/evaluator path (Docker integration in the current setup);
6. the selected result is re-scored independently against a held-out set and bound to hashes of candidate, scorer, data, runtime, and parameters.

See [`score-integrity-root-cause.md`](score-integrity-root-cause.md). This remains a blocker; the prototype is an isolated toy and does not fix the runner.

## Benchmark and evidence protocol

For each proposed quantum or genetic feature:

1. **Pre-register the question.** Name the task, metric, constraints, dataset split, stopping rule, and resource budget before runs.
2. **Use strong baselines.** Include the best available exact/approximate solver for small instances, random search, tuned classical search, and relevant task-specific heuristic. For QAOA, match total wall-clock/compute budget and include classical preprocessing, encoding, transpilation, shots, queuing, mitigation, and post-processing.
3. **Use repeated seeds and holdouts.** Report the number of trials, mean/median, dispersion or confidence intervals, failures, and held-out performance. No tuning on the final holdout.
4. **Measure end-to-end resources.** Record CPU/GPU time, energy if available, network/queue time, circuit executions/shots, provider cost, and result quality. A circuit-only metric is not an end-to-end advantage.
5. **Ablate the quantum contribution.** Compare classical-only, simulator, noisy-simulator, and hardware paths where available. Do not assume quantum hardware is better because the result is valid or because the candidate was produced by an evolutionary method.
6. **Replicate before claims.** No “quantum advantage” or “deep genetic AI beats gradient learning” claim without a predeclared metric, matched strong baselines, independently repeatable results, and an end-to-end improvement that survives the full cost/error accounting.

## Staged roadmap

| Stage | Deliverable | Gate |
|---|---|---|
| 0 — Research/design (now) | This brief, source review, internal-preview gate list | No provider calls; rights and evaluator blockers recorded |
| 1 — Local prototype (done in this workspace) | 2-4-4-1 neuroevolution toy plus local QAOA statevector simulator and backend protocol | Standard-library-only; deterministic test; explicitly not QPU evidence |
| 2 — Trusted evaluation core | Task output/scoring separation, least-privilege candidate execution, adversarial tests | Must pass root-cause acceptance tests; Docker integration available |
| 3 — Classical benchmark suite | Repeated-seed genetic/gradient/random baselines on a held-out task | Equal budgets, source/data hashes, signed-off evaluator |
| 4 — Quantum simulator adapter | Provider-neutral job/result schema; local and cloud simulators clearly labeled | No QPU execution; end-to-end benchmark and cost accounting |
| 5 — Real QPU experiment | One non-sensitive, well-formulated task with a chosen provider | Separate explicit operator consent, cost ceiling, data review, and hardware integration tests |
| 6 — Research-only quantum ML | Optional tiny hybrid module or QNLP experiment | Only if Stage 5 evidence justifies it; no end-to-end LLM replacement claim |

## Rights and provenance notes

The repository’s [software licence](https://github.com/google-deepmind/alphaevolve/blob/c42694909d50f92cb01c2d50916f022b1c7e74d1/LICENSE) is Apache-2.0, while its [contribution guide](https://github.com/google-deepmind/alphaevolve/blob/c42694909d50f92cb01c2d50916f022b1c7e74d1/CONTRIBUTING.md) requires a Google CLA/review. Separately, the AlphaEvolve paper’s [arXiv listing](https://arxiv.org/abs/2506.13131) identifies **CC BY-NC-ND 4.0** for the paper. Treat those as distinct rights layers: the repo’s software licence does not make the paper, figures, datasets, third-party code, or Studio-authored material freely interchangeable. Keep the existing `THIRD_PARTY_NOTICES.md`, record any reused source at file level, and do not finalize an Apache-2.0 licence direction for Studio-authored additions until ownership and all incorporated-material rights are confirmed. This memo paraphrases and links to research rather than reproducing paper text.

## Reading list: foundational theory and primary sources

### Evolution / genetic AI

- David E. Goldberg, *Genetic Algorithms in Search, Optimization, and Machine Learning* (1989), [Google Books record](https://books.google.com/books/about/Genetic_Algorithms_in_Search_Optimizatio.html?id=2IIJAAAACAAJ) — foundational GA operator/search treatment.
- Melanie Mitchell, *An Introduction to Genetic Algorithms* (1996; MIT Press paperback record), [MIT Press](https://mitpress.mit.edu/9780262631853/an-introduction-to-genetic-algorithms/) — accessible foundations, implementation, and theory discussion.
- Thomas Bäck, *Evolutionary Algorithms in Theory and Practice* (1996), [Oxford University Press](https://academic.oup.com/book/40791) — comparative mathematical treatment of GAs, evolution strategies, and evolutionary programming.
- Such et al., [Deep Neuroevolution](https://arxiv.org/abs/1712.06567) (2017/2018) — full-weight genetic search in deep RL; scope limitation noted above.
- Real et al., [Regularized Evolution](https://arxiv.org/abs/1802.01548) (2018/AAAI 2019) — age-regularized architecture search.
- Novikov et al., [AlphaEvolve](https://arxiv.org/abs/2506.13131) (2025) — LLM proposals inside evaluator-guided evolutionary program search.

### Quantum foundations / algorithms

- Michael A. Nielsen and Isaac L. Chuang, *Quantum Computation and Quantum Information*, 10th Anniversary Edition (2010), [Cambridge University Press](https://www.cambridge.org/9781107002173) — core reference for circuits, algorithms, noise, and error correction.
- Richard P. Feynman, [“Simulating Physics with Computers”](https://doi.org/10.1007/BF02650179) (1982) — foundational paper, not a textbook.
- Farhi, Goldstone & Gutmann, [“A Quantum Approximate Optimization Algorithm”](https://arxiv.org/abs/1411.4028) (2014) — primary QAOA paper.
- Cerezo et al., [“Variational Quantum Algorithms”](https://www.nature.com/articles/s42254-021-00348-9) (2021) — broad VQA review, including trainability, accuracy, and efficiency.
- McClean et al., [“Barren plateaus in quantum neural network training landscapes”](https://www.nature.com/articles/s41467-018-07090-4) (2018) — foundational trainability result for specified circuit classes.
- Zhang et al., [molecular geometry / OTOC study](https://arxiv.org/abs/2510.19550) (2025) — primary example of AlphaEvolve evolving quantum-circuit construction software later run on hardware.
- [IBM QAOA hardware tutorial](https://quantum.cloud.ibm.com/docs/en/tutorials/quantum-approximate-optimization-algorithm) — current provider-specific workflow reference; provider terms/access/cost must be rechecked at any future authorization.
- Balauca et al., [OpenReview submission on hybrid quantum language models](https://openreview.net/forum?id=TY6JBucZ56) — read with the rejection decision and meta-review in view; proof-of-feasibility is not proof of advantage.

## Local artifacts

- Prototype code: [`prototypes/genetic_quantum/`](../prototypes/genetic_quantum/)
- Offline prototype tests: [`tests/test_genetic_quantum_prototype.py`](../tests/test_genetic_quantum_prototype.py)
- Internal-preview gates: [`internal-preview-readiness.md`](internal-preview-readiness.md)
