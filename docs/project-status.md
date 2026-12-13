# Project status

**Release state:** local-first source release, Apache-2.0. Rights and provenance
review for this standalone scope is complete; see [`LICENSE`](../LICENSE) and
[`THIRD_PARTY_NOTICES.md`](../THIRD_PARTY_NOTICES.md).

AlphaEvolve Studio is an independent project maintained by
[@youssefkaroud](https://github.com/youssefkaroud). It is not affiliated with,
endorsed by, or maintained by Google DeepMind.

## Execution gates

The workbench separates *authoring and analysis* from *running candidate
programs*. That separation is enforced in [`evaluation_readiness.py`](../evaluation_readiness.py)
rather than documented as intent.

| Gate | State | Meaning |
| --- | --- | --- |
| `trusted-scoring` | **ready** | All 3 tasks score on the host and reproduce their in-container evaluator exactly |
| `isolation-integration` | **ready** | Docker backend under cgroup caps contains every adversarial case; every escape attempt was blocked |
| `docker-runtime` | missing | No Docker CLI on the host |
| `official-runner` | not configured | No separate `ALPHAEVOLVE_REPO` checkout |

`executionAllowed` is therefore **false** on this host, which has neither. Run
`python3 evaluation_readiness.py` for the live state; it reads the gates rather
than restating them.

**What this means in practice:** configuring a run, validating tasks, solving
declared QUBO coefficients, recording scores, and consulting the council all work
today. Executing a candidate program does not, and will not until the remaining
gates pass.

## Scope

Included: task scaffolding and static validation, terminal and web workbenches,
genetic/QAOA/hybrid solvers for declarative QUBO tasks, a provenance-bound SQLite
ledger, an advisory five-seat council, and an optional Spring Boot score sidecar.

Excluded: a model provider call path reachable from the browser or REST API, QPU
hardware execution, AST-level crossover of candidate source, and any claim of
quantum advantage. See [`project-review.md`](project-review.md) for verified
evidence and open gaps.

## Known limitations

- QAOA is a classical statevector simulation bounded to 20 variables, p=1 and
  a work budget per parameter search. It is a correctness fixture, not a
  performance benchmark.
- Genetic QUBO search is classical; no scaling claim is made.
- Isolation is enforced by namespaces with per-process rlimits on this host, not
  cgroup caps. Kernel exploits are out of scope for every userspace backend.
- The local REST service is unauthenticated and must stay on loopback.
