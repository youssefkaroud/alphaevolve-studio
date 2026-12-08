# Project status

AlphaEvolve Studio is the independent project maintained at [`@youssefkaroud`](https://github.com/youssefkaroud). This repository is its official public home. It is not affiliated with, endorsed by, or maintained by Google DeepMind.

**Project status:** local-first source release. Rights and provenance review for this published standalone scope is complete. See [`LICENSE`](../LICENSE) and [`THIRD_PARTY_NOTICES.md`](../THIRD_PARTY_NOTICES.md).

## Included

- Terminal and local web workbenches for task scaffolding, static validation, and request previews, plus offline Swagger UI at `/docs` backed by an OAS 3.0.3 contract.
- Per-task genetic candidate-population selection in the terminal AlphaEvolve adapter.
- Local genetic, QAOA, and hybrid solvers for declarative QUBO task configurations.
- A provenance-bound SQLite ledger (`studio_ledger/`) for servers, idempotent runs, trust-tier-isolated model/solver scores, observed run health, and archived council sessions, exposed through `studio.py` and `/api/v1/*`.
- A deterministic five-mindset advisory AI council (`studio_council/`) with rubric-first framing, evidence- and decision-bound principle citations, cross-review, single-model prompt packs, and guarded transcript ingest that cannot open execution gates (see [`ai-council-and-scores.md`](ai-council-and-scores.md)).
- An optional Spring Boot 3.3 / Java 17 score sidecar ([`services/score-service/`](../services/score-service/)) implementing the same domain on H2 (PostgreSQL mode) or PostgreSQL/Supabase, parity-tested against `studio_ledger` and verified with `mvn verify` in CI.
- Task templates, offline integration tests (including live OpenAPI response validation and a 20-request Newman suite), and separate research prototypes. Evidence and open gaps are tracked in [`project-review.md`](project-review.md).

## Search integrations

- **Candidate population:** a task can select tournament-based parent selection and elitist replacement. The upstream LLM/diff step remains the offspring proposal operator, and the task's configured evaluator remains the scoring path. The adapter changes only a temporary upstream checkout copy. It is not AST-level program crossover and does not remove the candidate-execution gate.
- **QUBO solver:** `studio.py solve TASK` runs the task-selected solver without importing or executing `program.py`. Genetic search is classical; QAOA runs on a local classical statevector simulator. QAOA is limited to 12 variables and p=1 in this integration. Small-instance exact classical results are shown for comparison.
- **Example:** [`tasks/interval_scheduling_qaoa/`](../tasks/interval_scheduling_qaoa/) configures genetic candidate selection and a QAOA solver for the same eight-job weighted scheduling instance. This is an integration check, not a performance or quantum-advantage claim.

## Separate research demos

- **Neuroevolution:** a 37-parameter `2-4-4-1` network trained on four XOR examples. The optional plateau-restart experiment has mixed toy-scale results; it is not established as a general improvement.
- **Max-Cut:** a classical statevector simulator, exact small-graph baseline, and bounded p=1 angle sweep. No QPU or provider is connected.

## Execution status

Candidate-program execution is disabled until trusted scoring and adversarial isolation are approved. Genetic candidate search therefore remains staged behind the existing terminal readiness gate. Model-driven runs remain terminal-only through the hidden-key wrapper and require explicit per-run paid-call consent. The web/API workbench makes no provider calls. Context compaction is previewable and opt-in, with the original request retained as fallback.

The local QUBO `solve` command is an offline, declarative solver path; it does not run candidate code and does not bypass the candidate-execution gate. It uses no model provider or quantum hardware.

For setup, tests, and commands, see the [README](../README.md). For implementation limits, see [`quantum-genetic-architecture-brief.md`](quantum-genetic-architecture-brief.md).
