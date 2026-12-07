# Genetic and quantum research plan

**Status:** research notes, not a shipped product capability or performance claim.

## Current implementation

The code is in [`prototypes/genetic_quantum/`](../prototypes/genetic_quantum/). The genetic demo evolves a small MLP on XOR and includes an optional plateau-restart experiment. The quantum demo provides a classical statevector simulator, an exact Max-Cut baseline, and a bounded p=1 angle sweep. There is no QPU adapter.

See [`project-status.md`](project-status.md) for current measurements and limitations.

## Next work

1. **Trusted evaluation:** keep candidate execution blocked until scores are computed outside candidate code and the configured isolation path passes adversarial tests.
2. **Genetic search:** test on a useful held-out task; compare against random and gradient-based baselines with paired seeds, equal budgets, and recorded failures.
3. **Quantum:** keep experiments task-specific. Compare end-to-end results against strong classical solvers, including compilation, shots, latency, and cost.
4. **Hardware:** only consider a QPU adapter after a separate per-run approval, provider and data review, cost limit, cancellation path, and benchmark plan.

## Operating principles

- The scorer and task constraints stay outside candidate code.
- Keep candidate lineage, seeds, task version, and resource use reproducible.
- Keep the web/API workbench offline; model calls remain terminal-only and consent-gated.
- QPU use requires separate authorization; model-call consent does not cover it.
- A simulator result is not a hardware result. No advantage claim without repeatable, matched end-to-end evidence.

## References

- [AlphaEvolve paper](https://arxiv.org/abs/2506.13131) — evolutionary program search.
- [Deep Neuroevolution](https://arxiv.org/abs/1712.06567) — genetic optimization of neural-network weights in selected tasks.
- [Regularized Evolution](https://arxiv.org/abs/1802.01548) — neural architecture search.
- [QAOA](https://arxiv.org/abs/1411.4028) — hybrid quantum-classical optimization.
- [Variational Quantum Algorithms review](https://www.nature.com/articles/s42254-021-00348-9) — open trainability and efficiency challenges.
