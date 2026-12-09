# AlphaEvolve Studio

A local workbench for authoring, validating, and scoring optimization tasks for the
AlphaEvolve runner, with everything running on your own machine.

> **Not affiliated with Google DeepMind.** AlphaEvolve Studio is an independent
> project maintained by [@youssefkaroud](https://github.com/youssefkaroud). The
> upstream AlphaEvolve source is separate and is not included here.

## What it does

Studio covers the work around an optimization run rather than the run itself:

| Capability | Where |
| --- | --- |
| Task scaffolding and static validation | `studio.py`, `templates/` |
| Terminal dashboard and CLI | `studio.py` |
| Local web API with offline Swagger UI | `local_studio/`, `studio_api.py` |
| Genetic, QAOA, and hybrid solvers for declarative QUBO tasks | `studio_search/` |
| Provenance-bound score and run ledger (SQLite) | `studio_ledger/` |
| Advisory multi-seat council with guarded transcript ingest | `studio_council/` |
| Optional Spring Boot score sidecar on H2 or PostgreSQL | `services/score-service/` |
| Standalone research demos (not wired into task execution) | [`prototypes/genetic_quantum/`](prototypes/genetic_quantum/README.md) |

**Candidate-program execution is disabled.** Studio ships with an execution gate
that fails closed: `executionAllowed` stays `false` until trusted scoring and
adversarial isolation are both satisfied. The local solvers optimize coefficients
declared in `task.yaml` and never execute a task's `program.py`.

## Requirements

- Python 3.10+
- JDK 11+ for the web workbench and REST API
- JDK 17+ and Maven 3.9+ only if you want the optional Spring sidecar

Install the one runtime dependency used for YAML parsing:

```bash
python3 -m pip install -r requirements-studio.txt
```

## Quick start

```bash
python3 studio.py                                  # terminal dashboard
python3 studio.py catalog                          # list tasks and templates (each has its own README)
python3 studio.py validate                         # validate tasks and templates
python3 studio.py solve tasks/interval_scheduling_qaoa
python3 studio.py new my_task --type python
```

The `solve` command runs the solver configured in the task's `task.yaml`. For
`interval_scheduling_qaoa` that is a QAOA p=1 sweep on a local classical
statevector simulator; exact classical results are included for comparison.

### Web workbench

```bash
./run_local_studio.sh
```

Open <http://127.0.0.1:8765> for the workbench and
<http://127.0.0.1:8765/docs> for Swagger UI. The interface is served from
vendored assets with no CDN, and the service binds to loopback only.

## Task-configurable search

A task can declare an optional top-level `studio_search` block in `task.yaml`.

**Candidate population** (`candidate_search.method: genetic`) selects parents by
tournament and replaces the population elitistically. The upstream prompt/diff
step still proposes offspring and the configured evaluator still scores them.
This is population management, not AST-level crossover of source code.

**QUBO solver** (`solver.method: genetic`, `qaoa`, or `hybrid`) optimizes the
coefficients in `task.yaml`. It never imports or executes the task program.

QAOA here means a **classical statevector simulation**, bounded to 12 binary
variables and a p=1 angle grid. There is no QPU adapter and no quantum-advantage
claim. Genetic search is a classical algorithm.

## Provenance ledger

`solve --record`, `council --record`, and `studio.py ledger …` store
provenance-bound observations in SQLite under `.studio/` (override with
`STUDIO_LEDGER_DB`). Writes are idempotent by key plus a normalized content
digest: a replay returns `200`, a conflicting reuse of a key returns `409`.

Rankings are partitioned by `(task, metric, trust_tier)` so that a verified
result is never mixed with a diagnostic one:

| Tier | Meaning | Ranked |
| --- | --- | --- |
| `exact_classical` | Exhaustive reference | yes |
| `trusted_rescore` | Rescored outside the candidate | yes |
| `local_simulator` | Classical simulation | diagnostics only |
| `classical_heuristic` | Genetic or other heuristic | diagnostics only |
| `advisory_council` | Council opinion | audit only |
| `untrusted_candidate_claim` | Claimed by a candidate | audit only |

## Advisory council

`studio.py council` runs five seats (Conductor, Evolutionary Explorer, QUBO and
Evidence Scientist, Integrity and Safety Adversary, Synthesizer) over a rubric,
then cross-reviews against claim IDs and produces a verdict with explicit
`necessary`, `notNecessary`, `optional`, `gaps`, `dropped`, and `dissent` buckets.

Deliberation can run with no model call at all (`--prompt-pack` exports the brief),
and `council-ingest` validates an incoming transcript against live readiness.
Safety is re-derived from `evaluation_readiness.py` on every ingest, so a
transcript cannot open an execution gate. Consensus is always advisory.

## Safety model

- **Candidate execution is blocked.** The gate is in `evaluation_readiness.py`
  and is enforced by `run_task.py`. `--trusted-scoring` defaults to `enforce`, so
  a run refuses to continue when the controller cannot confirm a candidate's score.
- **No credentials in the browser or REST layer.** The API has no key field, rejects
  credential headers, and makes no provider calls.
- **Paid model calls need explicit per-run consent** through the terminal wrapper
  (`--allow-paid-model-calls`). That flag is consent, not a spending cap.
- **Keep the service on loopback.** The local API is unauthenticated by design.

Read `GET /api/v1/readiness` or run `python3 evaluation_readiness.py` to see the
current gate state.

## Tests

```bash
python3 -m pytest tests -q                        # full suite
python3 -m pytest tests -m "not slow" -q          # fast loop
python3 -m unittest discover -s tests             # unittest-compatible runner
```

The suite covers the domain and store, CLI, council protocol, both wire codecs,
the aspect weaver, the provider registry, the Java REST surface, live OpenAPI
response validation, and parity between the Python ledger and the Spring sidecar.
Tests that need a JDK or Docker skip cleanly when those are unavailable.

## Repository layout

```
studio.py               CLI and terminal dashboard
studio_api.py           stdin/stdout ops behind the Java REST layer
evaluation_readiness.py fail-closed execution gate
run_task.py             task runner; enforces trusted scoring
run_secure.sh           terminal wrapper for live model runs
studio_ledger/          provenance store and domain model
studio_council/         advisory deliberation
studio_search/          genetic and QAOA solvers for declarative QUBO
studio_isolation/       namespace and Docker sandbox backends
studio_trusted/         controller-side scoring and adversarial matrix
studio_aspects/         cross-cutting boundary weaver
studio_codec/           TOON and XML wire formats
studio_providers/       provider selection, key names only
tasks/                  task instances
templates/              task scaffolding
local_studio/           Java web server and browser assets
services/score-service/ optional Spring Boot sidecar
docs/                   design notes, review, and evidence
prototypes/             standalone research demos
```

## Documentation

- [`docs/ai-council-and-scores.md`](docs/ai-council-and-scores.md) — council protocol, trust tiers, surface parity
- [`docs/local-web-workbench.md`](docs/local-web-workbench.md) — REST surface and error shapes
- [`docs/terminal-workbench.md`](docs/terminal-workbench.md) — command reference
- [`docs/score-integrity-root-cause.md`](docs/score-integrity-root-cause.md) — why trusted scoring exists
- [`docs/project-status.md`](docs/project-status.md) — current gate state and scope
- [`docs/project-review.md`](docs/project-review.md) — verified evidence and open gaps
- [`docs/quantum-genetic-architecture-brief.md`](docs/quantum-genetic-architecture-brief.md) — how the search integration fits together
- [`CHANGELOG.md`](CHANGELOG.md) — release history
- [`SUPPORT.md`](SUPPORT.md) — where to ask questions

## Contributing

See [`CONTRIBUTING.md`](CONTRIBUTING.md). Security reports go through
[`SECURITY.md`](SECURITY.md); participation is covered by
[`CODE_OF_CONDUCT.md`](CODE_OF_CONDUCT.md).

## License

Apache-2.0. See [`LICENSE`](LICENSE) and [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md).
