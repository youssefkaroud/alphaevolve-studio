# AlphaEvolve Studio

> **Independent project.** This is the official public repository for AlphaEvolve Studio, maintained by [`@youssefkaroud`](https://github.com/youssefkaroud). It is **not affiliated with, endorsed by, or maintained by Google DeepMind**. The upstream AlphaEvolve source is separate and is not included here.

AlphaEvolve Studio is a local workbench for preparing and checking optimization tasks for use with the upstream AlphaEvolve runner. It includes task templates, static validation, a terminal interface, a local web/API workbench, and a few small optimization research demos.

**Current release:** local-first workbench. Candidate evaluation remains disabled until trusted scoring and isolation checks are approved.

## Quick start

Requirements: Python 3.10+. JDK 11+ is needed for the web/API workbench.

```bash
python3 studio.py                         # open the terminal dashboard
python3 studio.py catalog                 # list tasks and templates
python3 studio.py validate                # validate tasks and templates
python3 studio.py new my_task --type python
python3 -m unittest discover -s tests -v
```

For a dry run, provide a separate upstream AlphaEvolve checkout:

```bash
bash run_secure.sh tasks/my_task --repo /path/to/alphaevolve --dry-run
```

Dry runs and static validation do not execute candidate code or call a model provider.

## Local web workbench

Start the interface with:

```bash
./run_local_studio.sh
```

Then open <http://127.0.0.1:8765>. The service binds to loopback by default. It supports task browsing, scaffolding, static validation, request previews, and readiness checks. The browser and REST API have no model-key field and make no provider calls. Evaluation submissions return HTTP 423 while the safety gates are closed.

See [`docs/local-web-workbench.md`](docs/local-web-workbench.md) for the API details and [`postman/README.md`](postman/README.md) for the local REST checks.

## Safety and execution

- Candidate execution remains blocked until trusted scoring and adversarial isolation checks pass.
- Any future live model run must go through the terminal wrapper, use hidden key input, and receive explicit per-run paid-call consent.
- Request-context compaction is previewable and opt-in. The original context remains the fallback.
- Do not expose the unauthenticated local service to a public network.

The current evaluator has a documented score-integrity limitation; see [`docs/score-integrity-root-cause.md`](docs/score-integrity-root-cause.md). The readiness gate is intentional and must not be bypassed.

## Genetic and quantum prototypes

The isolated demos are in [`prototypes/genetic_quantum/`](prototypes/genetic_quantum/). They are not part of the task runner.

- **Genetic search:** a small `2-4-4-1` network trained on the four XOR examples, with an optional plateau-restart experiment and paired-seed benchmark. The restart variant has mixed results; it is not established as an improvement.
- **QAOA:** a local classical statevector simulator, exact small-graph Max-Cut baseline, and bounded p=1 angle sweep. There is no QPU adapter or hardware execution.

Run the demos:

```bash
python3 -m prototypes.genetic_quantum neuroevolve --seed 7
python3 -m prototypes.genetic_quantum neuro-benchmark --seed 1 --runs 20 \
  --population 32 --generations 20 --stagnation-patience 3
python3 -m prototypes.genetic_quantum qaoa-sweep --seed 7 --shots 256 --grid-size 12
```

See the [prototype notes](prototypes/genetic_quantum/README.md) and [project status](docs/project-status.md) for scope and current results. These demos do not use a model provider, network service, or quantum hardware.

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
