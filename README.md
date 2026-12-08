# AlphaEvolve Studio

> **Independent project.** This is the official public repository for AlphaEvolve Studio, maintained by [`@youssefkaroud`](https://github.com/youssefkaroud). It is **not affiliated with, endorsed by, or maintained by Google DeepMind**. The upstream AlphaEvolve source is separate and is not included here.

AlphaEvolve Studio is a local workbench for preparing and checking optimization tasks for the upstream AlphaEvolve runner. It includes task templates, static validation, a terminal interface, a local web/API workbench, a task-configurable genetic candidate population, and local solvers for binary quadratic optimization problems.

**Current release:** local-first workbench with offline genetic/QUBO search. Candidate-program evaluation remains disabled until trusted scoring and isolation checks are approved.

## Quick start

Requirements: Python 3.10+. Install the YAML dependency for task validation and solver commands with `python3 -m pip install -r requirements-studio.txt`. JDK 11+ is needed for the web/API workbench.

```bash
python3 -m pip install -r requirements-studio.txt
python3 studio.py                         # open the terminal dashboard
python3 studio.py catalog                 # list tasks and templates
python3 studio.py validate                # validate tasks and templates
python3 studio.py solve tasks/interval_scheduling_qaoa
python3 studio.py new my_task --type python
python3 -m unittest discover -s tests -v
```

The example `solve` command runs a task-configured QAOA p=1 sweep on Studio's local classical statevector simulator. It does not execute `program.py`, call a model provider, or submit a QPU job.

For a dry run against a separate upstream AlphaEvolve checkout:

```bash
bash run_secure.sh tasks/interval_scheduling_qaoa --repo /path/to/alphaevolve --dry-run
```

Dry runs and static validation do not execute candidate code or call a model provider. The genetic database patch is applied only to a temporary copy of the upstream checkout and fails closed if its expected source hooks change.

## Task-configurable search

Tasks may define an optional top-level `studio_search` block in `task.yaml`:

- `candidate_search.method: genetic` selects a scored candidate population with tournament parent selection and elitist replacement. AlphaEvolve's existing prompt/diff step proposes offspring; the configured evaluator remains responsible for scoring them. The integration does not implement AST-level crossover or mutation of source code.
- `solver.method` can be `genetic`, `qaoa`, or `hybrid` for a declarative QUBO. Run it with `python3 studio.py solve TASK`; it uses only the coefficients in `task.yaml` and never imports or executes the task's program.

[`tasks/interval_scheduling_qaoa/`](tasks/interval_scheduling_qaoa/) configures both paths for one eight-job scheduling instance. Its QUBO uses a penalty for every overlapping job pair and includes an exact classical reference for comparison. This is a small integration fixture, not evidence that QAOA is faster or better than a classical optimizer.

QAOA uses a **local classical statevector simulator**, currently bounded to 12 binary variables and a p=1 angle grid. Genetic QUBO search is a classical algorithm. Exact references are automatically reported for small instances. There is no QPU adapter or hardware execution, and no quantum-advantage claim is made.

## Local web workbench

Start the interface with:

```bash
./run_local_studio.sh
```

Then open <http://127.0.0.1:8765>. The service binds to loopback by default. It supports task browsing, scaffolding, static validation, request previews, and readiness checks. The browser and REST API have no model-key field and make no provider calls. Evaluation submissions return HTTP 423 while the candidate-execution safety gates are closed.

See [`docs/local-web-workbench.md`](docs/local-web-workbench.md) for the API details and [`postman/README.md`](postman/README.md) for the local REST checks.

## Safety and execution

- Candidate-program execution remains blocked until trusted scoring and adversarial isolation checks pass. The local `solve` command optimizes a declarative QUBO and does not open that gate.
- Any future live model run must go through the terminal wrapper, use hidden key input, and receive explicit per-run paid-call consent.
- Request-context compaction is previewable and opt-in. The original request remains the fallback.
- Do not expose the unauthenticated local service to a public network.

The current evaluator has a documented score-integrity limitation; see [`docs/score-integrity-root-cause.md`](docs/score-integrity-root-cause.md). The readiness gate is intentional and must not be bypassed.

## Separate research prototypes

The examples in [`prototypes/genetic_quantum/`](prototypes/genetic_quantum/) remain standalone research demos; they are separate from the task-configurable search above.

- **Neuroevolution demo:** a small `2-4-4-1` network trained on four XOR examples, with an optional plateau-restart experiment and paired-seed benchmark. Results are mixed and do not establish general improvement.
- **Max-Cut demo:** a local classical statevector simulator, exact small-graph baseline, and bounded p=1 angle sweep. There is no QPU adapter or hardware execution.

Run the demos:

```bash
python3 -m prototypes.genetic_quantum neuroevolve --seed 7
python3 -m prototypes.genetic_quantum neuro-benchmark --seed 1 --runs 20 \
  --population 32 --generations 20 --stagnation-patience 3
python3 -m prototypes.genetic_quantum qaoa-sweep --seed 7 --shots 256 --grid-size 12
```

See the [prototype notes](prototypes/genetic_quantum/README.md), [project status](docs/project-status.md), and [integration notes](docs/quantum-genetic-architecture-brief.md) for current scope and limits. Neither the prototypes nor the local QUBO solver use a model provider, network service, or quantum hardware.

## Development

```bash
python3 -m unittest discover -s tests -v
python3 studio.py validate
bash -n run_secure.sh run_local_studio.sh run_java_studio_client.sh
node --check local_studio/web/assets/studio.js
```

The GitHub Actions workflow runs the local tests, validation, and REST/OpenAPI checks. No provider credentials are used. Contribution and repository policies are in [`CONTRIBUTING.md`](CONTRIBUTING.md), [`GOVERNANCE.md`](GOVERNANCE.md), [`SECURITY.md`](SECURITY.md), and [`CODE_OF_CONDUCT.md`](CODE_OF_CONDUCT.md).

## License

Licensed under Apache-2.0. Rights and provenance review for the published standalone source was completed by the project owner. Third-party material is listed in [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md).
