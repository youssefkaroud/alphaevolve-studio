# Project status

AlphaEvolve Studio is the independent project maintained at [`@youssefkaroud`](https://github.com/youssefkaroud). This repository is its official public home. It is not affiliated with, endorsed by, or maintained by Google DeepMind.

**Project status:** local-first source release. Rights and provenance review for this published standalone scope is complete. See [`LICENSE`](../LICENSE) and [`THIRD_PARTY_NOTICES.md`](../THIRD_PARTY_NOTICES.md).

## Included

- Terminal and local web workbenches for task scaffolding, static validation, and request previews.
- Task templates and offline tests.
- Isolated genetic-search and QAOA research demos in [`prototypes/genetic_quantum/`](../prototypes/genetic_quantum/).

## Research demos

- **Genetic:** a 37-parameter `2-4-4-1` network trained on the four XOR examples. An optional plateau-restart variant is available with a paired-seed benchmark. In a 20-seed smoke test, both variants got all four labels right in 19 runs; the restart variant had a worse mean MSE and a slightly better median. This is mixed, toy-scale evidence—not a general improvement.
- **Quantum:** a classical statevector simulator, exact Max-Cut baseline, and bounded p=1 angle sweep. On a three-node triangle, a 12×12 sweep gave expected cut 1.96875 versus the classical optimum of 2. No QPU or provider is connected.

## Execution status

Candidate evaluation is disabled until trusted scoring and adversarial isolation are approved. Model-driven runs remain terminal-only through the hidden-key wrapper and require explicit per-run paid-call consent. The web/API workbench makes no provider calls. Context compaction is previewable and opt-in, with the original request retained as fallback.

For setup, tests, and commands, see the [README](../README.md). For the longer research plan, see [`quantum-genetic-architecture-brief.md`](quantum-genetic-architecture-brief.md).
