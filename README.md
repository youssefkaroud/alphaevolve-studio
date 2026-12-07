# AlphaEvolve Studio

> **Unofficial project.** AlphaEvolve Studio is an independent task-scaffolding and evaluation toolkit; it is not affiliated with, endorsed by, or maintained by Google DeepMind. The official AlphaEvolve repository is a separate prerequisite and is not included here.

AlphaEvolve Studio provides reusable templates, an offline-first terminal workbench, and a local web/Java REST workbench for code optimisation tasks, including deep-learning experiments. Clone the official repository separately and pass its path with `--repo`. The local web UI and REST API expose no model-key field and make no provider calls. Candidate execution is currently fail-closed until trusted scoring and adversarial isolation gates pass; when execution is approved, the terminal wrapper retains hidden `GEMINI_API_KEY` input and per-run paid-call consent.

AlphaEvolve is not a universal automatic importer. Each subject needs a **program**, a **deterministic evaluator** and a **score to maximise**. Studio scaffolds tasks and prepares requests; candidate execution is currently blocked by the unresolved scoring/isolation gate. Any future winner still requires human review and independent validation.

## What “official project” means

- **Official within your organization:** create the source repository and tracking project under the organization and team you choose. A Linear project is organizational tracking—not upstream endorsement. Before public release, finish the rights/provenance audit, verify third-party notices, and confirm the intended license. The Studio's Apache-2.0 direction is conditional on having those rights.
- **Officially endorsed by AlphaEvolve upstream:** only the upstream maintainers can confer that status, for example by accepting or recognizing a contribution. This Studio is currently independent and not endorsed; publishing it under your own organization would not change that.

No upstream contribution has been accepted or endorsed; upstream recognition remains a separate maintainer decision.

## Studio terminal workbench

`studio.py` is the main offline-first terminal interface. It adds a dashboard,
asset catalog, environment diagnostics, static task validation, test runner,
run-log metadata, and named task scaffolding while keeping the existing direct
scripts available.

```bash
python3 studio.py                                      # dashboard
python3 studio.py catalog                              # tasks and templates
python3 studio.py doctor --repo /path/to/alphaevolve    # local prerequisites
python3 studio.py validate                             # all tasks and templates
python3 studio.py test                                 # no-model test suite
python3 studio.py new schedule_demo --type scheduling --dry-run
```

Set `ALPHAEVOLVE_REPO=/path/to/alphaevolve` to avoid repeating the repository
path. `python3 studio.py run TASK_DIR --dry-run` delegates to `run_secure.sh`.
Candidate evaluation and live evolution are currently blocked before Docker or
hidden-key input until trusted scoring and adversarial isolation checks pass.
The wrapper remains the only supported terminal path for any later live run
and retains explicit per-run paid-call consent. `doctor` probes the local
Docker daemon only when you explicitly pass `--probe-docker`.

## Local web and Java REST workbench

The local-first UI and JDK-only Java REST service are part of the standalone
Studio (not the separate Jakarta/SOA demo). No Maven, package manager, model
key, or provider account is needed to start the interface. Requirements: JDK
11+ and Python 3.10+.

```bash
./run_local_studio.sh
# Open http://127.0.0.1:8765
```

The server binds to loopback by default. It serves the browser UI and REST API
from the same origin, with a strict local Host/Origin check and no CORS allow
list. The UI can browse tasks/templates, scaffold a task, run static validation,
and preview exact duplicate removal from a separate request-context field. It
has no API-key field, rejects unknown credential fields/common key-like text,
and never calls a provider. The generic evaluation form and API route remain
visible but return HTTP 423 while readiness is blocked; the request is not
stored and candidate code is not run. Even if the safety gates later pass,
model-driven execution stays terminal-only so the existing hidden-key prompt
and consent flow remain in force.

A small Java client is included:

```bash
./run_java_studio_client.sh http://127.0.0.1:8765
```

The machine-readable REST contract is at `http://127.0.0.1:8765/openapi.yaml`.
The endpoint accepts only fixed local operations—catalog, readiness, static
validation, scaffold creation, and request preview. It does not accept command
text, arbitrary paths, or credential fields. Do not expose the server to a public
network; if you deliberately bind beyond loopback for a trusted preview, set
`STUDIO_HOST` and `STUDIO_ALLOWED_HOSTS` deliberately and retain platform-level
access controls.

### REST API tests

A Postman v2.1 collection and Newman/OpenAPI validation instructions are in
[`postman/README.md`](postman/README.md). The collection checks the local
status/readiness/catalogue, static validation, request preview, credential
rejection, the fail-closed evaluation route, and the served OpenAPI document;
it uses synthetic data and makes no provider calls.

Request-size estimates use a simple UTF-8-bytes/4 heuristic, not the model
provider's tokenizer. Only exact duplicate paragraphs in the additional
`context` field are proposed for removal; the original text remains the
fallback and no summarization is attempted. For a terminal task, preview with
`python3 studio.py request-preview TASK_DIR [--context PATH]`. If reviewed,
select compaction explicitly with both `--request-context PATH` and
`--compact-request-context`; the runner applies the selected context only to its
temporary upstream prompt before each model call. The task contract, protected
source and evaluator are not rewritten. Approximate token savings are
per-request and task-specific; the aspirational 90%/60%/2x targets are not
measured or guaranteed by this build.

For full YAML schema checks, install the optional local validation dependency:

```bash
python3 -m pip install -r requirements-studio.txt
```

Validation uses safe YAML loading with duplicate-key rejection. Without PyYAML,
program preflight still runs, but the YAML schema portion is reported as skipped.
Run-log content is hidden by default; `studio.py report TASK --tail N` displays
it only on request because logs may contain sensitive data.

## Quick start

Create a task:

```bash
python3 studio.py new my_task --type python
```

Or create deep-learning, sensor-fusion, or weighted-scheduling starting points:

```bash
python3 studio.py new my_dl_task --type deep-learning
python3 studio.py new sonar_fusion --type sensor-fusion
python3 studio.py new schedule_demo --type scheduling
```

Statically validate a task and prepare a no-execution dry run:

```bash
python3 studio.py validate tasks/sonar_fusion
bash run_secure.sh tasks/sonar_fusion --repo /path/to/alphaevolve --dry-run
```

`--eval-only` and live model runs are currently blocked by the readiness gate;
no candidate code or Docker container is started, and no API-key prompt appears.

Edit the generated files:

```text
tasks/my_task/
├── program.py       # EVOLVE-BLOCK plus protected evaluate()
├── task.yaml        # objective, model budget and modules
├── requirements.txt # Docker evaluator dependencies
└── README.md
```

The terminal wrapper is still the supported execution path, but its readiness gate currently blocks both Docker evaluation and live evolution. It checks that gate before Docker access and before any hidden key prompt. A dry run remains available:

```bash
PYTHON_BIN=/path/to/venv/bin/python \
bash run_secure.sh tasks/my_task --repo /path/to/alphaevolve --dry-run
```

When candidate execution is later approved, live model runs will still require
`--allow-paid-model-calls`, even if a key is already in the environment. That
flag is a per-invocation acknowledgement of possible API charges—not a dollar
cap or provider-side limit. `--dry-run` and `--eval-only` are mutually
exclusive; while the readiness gate is closed, `--eval-only` is blocked too.
No live model run was authorized or performed in this review.

The optional request-context flow is separate from the protected task files:

```bash
python3 studio.py request-preview tasks/my_task --context tasks/my_task/request_context.txt
bash run_secure.sh tasks/my_task --repo /path/to/alphaevolve \
  --request-context tasks/my_task/request_context.txt --compact-request-context --dry-run
```

The preview is local and does not call a provider. Original context is the
default; compaction is explicit and only deduplicates exact repeated
paragraphs. `--dry-run` verifies CLI wiring but does not show or send an actual
provider prompt.

After both readiness approval and explicit per-run paid-call authorization,
the wrapper is designed to prompt for `GEMINI_API_KEY` with hidden input and
pass it through the runner environment rather than a command-line argument.
The external runner inherits the key and could expose it; protect the terminal,
process environment and run logs. The web UI and Java REST API never receive it.

Results are written to:

```text
tasks/<task-name>/runs/latest_run.log
```

## Local checks

Run the standard-library regression suite without Docker, an API key or model calls:

```bash
python3 -m unittest discover -s tests -v
```

These checks cover the terminal dashboard/catalog, safe task scaffolding, task-schema and static source validation, the direct/wrapper execution gates, request-context preview and runner patch, Java REST and client behavior, credential rejection, the score-parser limitations, the weighted-scheduling benchmark, and the local self-improvement task's 64 valid and 12 invalid cases. The parser attack tests are expected findings, not security passes. Tests require no Docker, API key or provider call and do not establish that the external runner is operational. See [`docs/score-integrity-root-cause.md`](docs/score-integrity-root-cause.md) and [`docs/upstream-recognition-plan.md`](docs/upstream-recognition-plan.md).

## Task contract

Every `program.py` must:

1. contain one `# EVOLVE-BLOCK-START` / `# EVOLVE-BLOCK-END` region;
2. define `evaluate()`;
3. return `{"scores_to_maximize": {...}, "output_artifacts": ...}`;
4. use a fixed seed and bounded runtime where relevant;
5. reject malformed or non-finite candidates with a very low score;
6. avoid network access, secrets and uncontrolled side effects.

The host preflight parses the task source, checks for one non-empty, correctly ordered evolve block and a top-level `evaluate()` function; it does not execute task code. The Studio terminal adds safe YAML schema checks and rejects duplicate mapping keys when optional PyYAML is installed. Candidate execution is currently blocked in both the terminal runner and REST API. The upstream `DockerEvaluator` remains untrusted for adversarial scores until a task-specific independent scorer and the required Docker adversarial integration checks pass. Isolation properties also depend on the upstream AlphaEvolve revision and host Docker configuration; the wrapper does not certify container security.

## Algorithmic optimization

The weighted-scheduling template demonstrates a second, discrete optimization style: candidates return a set of job indices, while a protected deterministic evaluator checks feasibility and compares reward with an exact dynamic-programming reference. Its 16 seeded scenarios, validity metric, and bounded input size make it suitable for local regression work. Like every task in this Studio, its returned score is not a trusted security signal against adversarial candidate code.

## Evolutionary-AI and quantum research prototype

The isolated local prototype in `prototypes/genetic_quantum/` demonstrates a tiny two-hidden-layer genetic neural network and a provider-neutral QAOA interface with a local statevector simulator. The simulator runs on the classical CPU; it is not a QPU run and does not establish quantum advantage. The prototype uses only the Python standard library and has no model, network, or provider integration. See [`docs/quantum-genetic-architecture-brief.md`](docs/quantum-genetic-architecture-brief.md) and [`docs/internal-preview-readiness.md`](docs/internal-preview-readiness.md) for the research recommendation and current preview gates.

Run locally from the Studio directory:

```bash
python3 -m prototypes.genetic_quantum neuroevolve --seed 7
python3 -m prototypes.genetic_quantum qaoa-demo --seed 7 --shots 2048
```

These demos are distinct from the AlphaEvolve task runner. No model/API spend or QPU execution is authorized by their presence.

## Deep-learning guidance

The included PyTorch template evolves a small MLP and training constants on synthetic data. For a real project:

- use a fixed training/validation split and keep the final test set untouched;
- cap epochs, candidate time and memory;
- set random seeds and CPU thread counts;
- score validation quality with a complexity or stability penalty when appropriate;
- inspect failures as well as the best score;
- retrain and validate the selected candidate in your normal pipeline;
- never promote a candidate only because its validation number improved.

The official evaluator is CPU-only by default. GPU use requires NVIDIA Container Toolkit and a custom evaluator modification; this studio does not enable GPU access automatically. Large frameworks may also require a larger `--eval-memory` value and a longer first Docker build.

## Model and cost

The default model identifier is `gemini-3.5-flash-lite`. Google's Gemini API model reference listed it as a stable model when checked on 2026-12-06; availability, pricing, quota and data-use terms can change, so verify them again before running the tool. Do not assume that API calls are free.

- <https://ai.google.dev/gemini-api/docs/models/gemini-3.5-flash-lite>
- <https://ai.google.dev/gemini-api/docs/pricing>
- <https://ai.google.dev/gemini-api/docs/billing>

Choose another model with `--model <model-id>` if required.

## Security model

- The web UI and Java REST API have no key field, reject unknown credential fields, and do not call a provider. When candidate execution is approved, the hidden key prompt remains terminal-only; the external runner inherits the key, so protect the terminal, process environment and run logs.
- Studio's `run_secure.sh` and `run_task.py` fail closed before Docker evaluation or model-driven candidate execution until readiness passes. Dry-run, static validation, catalog, scaffold creation, and context preview do not execute candidate code.
- The host preflight uses static parsing and does not import or call task code. Docker isolation depends on the exact upstream revision and host configuration; it is not a guarantee against every unintended behaviour.
- Do not paste API keys into chat, source files, browser requests, logs or command-line arguments.

### Upstream evaluator-integrity caveat

The separate official checkout reviewed for this release work was `google-deepmind/alphaevolve` at commit `c42694909d50f92cb01c2d50916f022b1c7e74d1`. In that revision, `DockerEvaluator` parses the **last** occurrence of a fixed result separator from candidate-controlled stdout. An open upstream report demonstrates that evaluated code can print a later separator and forged JSON (for example, from an exit handler), causing the runner to accept a fabricated score: [google-deepmind/alphaevolve#1](https://github.com/google-deepmind/alphaevolve/issues/1). This is a score-integrity flaw; it is not, by itself, evidence of a host escape.

`run_task.py` patches only its temporary upstream copy to accept exactly one separator and reject zero or multiple occurrences. It rejects the reported trailing-forgery pattern, but candidate code can override global `print` so the wrapper emits one separator and forged JSON. A no-Docker test demonstrates this, and another models the same bypass against the random-token/first-split parser proposed in the currently open upstream [PR #2](https://github.com/google-deepmind/alphaevolve/pull/2). Those are defense-in-depth measures, not a root-cause fix or score-integrity guarantee. A real fix needs a task-specific trusted scorer outside the candidate process that independently recomputes scores from validated candidate output; see [`docs/score-integrity-root-cause.md`](docs/score-integrity-root-cause.md) and the unsent [`upstream-recognition-plan.md`](docs/upstream-recognition-plan.md). No Docker integration test was possible in this review. Independently re-score promoted candidates and do not use this evaluator for adversarial or security-critical evaluation.

## Call and spend limits

`--budget` overrides AlphaEvolve's configured step count in a temporary task copy; it is not a monetary spending cap. Candidate execution is currently blocked by readiness gates; after those pass, live runs will still require `--allow-paid-model-calls`, which is not a dollar cap. With multiple `num_coroutines`, the upstream loop can have concurrent steps in flight, so a small overrun is possible. The supplied tasks set `num_coroutines: 1`, but that still does not cap retries, token usage or API charges. Set a separate provider-side spending limit before any model-driven run and check current model availability, pricing, quota and terms.

## Promotion policy

A generated candidate is not imported automatically. Before using it:

1. inspect the generated `EVOLVE-BLOCK`;
2. rerun its evaluator and compare against the seed;
3. check safety, reproducibility and complexity;
4. port only the approved change into the real project;
5. run the project's normal tests;
6. record the result and keep the original seed for rollback.

## License

Apache-2.0 is the proposed direction for Studio-authored source and documentation, **conditional on rights/provenance confirmation**; see `LICENSE` and `THIRD_PARTY_NOTICES.md`. Do not treat the presence of an Apache license file as confirmation that all Studio-authored additions or incorporated material are cleared. The pre-existing verification JSON snapshots have no revision or provenance records, so confirm rights to redistribute them—or omit them from any broader distribution—before publication.

## Files

- `studio.py` — offline-first terminal workbench for dashboard, catalog, diagnostics, validation, tests, reports, scaffolding, and request-size previews.
- `CHANGELOG.md` — local development notes; not a public release record.
- `run_task.py` — official-runner wrapper with static preflight, fail-closed candidate-execution readiness checks, per-run spend authorization, temporary resource/budget overrides, optional request-context injection, and the documented defense-in-depth parser patch.
- `run_secure.sh` — hidden-key wrapper; blocks candidate execution before Docker/key input until the trusted-scoring and isolation gates pass, then retains per-run live-call consent.
- `run_local_studio.sh` and `local_studio/` — JDK-only local web/REST workbench, browser UI, fixed local API operations, and a small Java API client.
- `run_java_studio_client.sh` — compiles and runs the JDK-only Java client example; no credentials are accepted.
- `evaluation_readiness.py` — shared fail-closed readiness status for terminal and REST surfaces; both evidence flags remain false in this snapshot.
- `request_optimizer.py` — conservative local preview/compactor that only removes exact duplicate paragraphs from an explicitly supplied context field.
- `new_task.py` — dynamically discovers templates, safely stages new task folders, and renders the chosen task name into its metadata.
- `requirements-studio.txt` — optional PyYAML dependency for safe YAML schema validation in the terminal workbench.
- `LICENSE` and `THIRD_PARTY_NOTICES.md` — intended Apache-2.0 terms and attribution for the adapted upstream parser fragment; rights confirmation remains a release gate.
- `tests/` — no-provider tests for terminal behavior, scaffolding, schema/preflight checks, score-parser limitations, readiness gates, request compaction, scheduling behavior, and the local self-improvement task; Java REST tests start a loopback-only server.
- `docs/terminal-workbench.md` — command reference and safe terminal workflows.
- `docs/local-web-workbench.md` — local UI/API setup, privacy boundary, and endpoint behavior.
- `local_studio/web/openapi.yaml` — REST contract; it intentionally defines no credential or provider-call endpoint.
- `docs/quantum-genetic-architecture-brief.md` — cited research and design direction for deep evolutionary search and genuine quantum-classical integration.
- `docs/internal-preview-readiness.md` — current internal-preview decision, gates, no-spend scope, and stop rules.
- `docs/internal-preview-feedback-template.md` — feedback form for an approved internal preview.
- `prototypes/genetic_quantum/` — local standard-library neuroevolution and classical statevector/QAOA interface prototype; no provider integration.
- `docs/score-integrity-root-cause.md` — threat analysis and acceptance criteria for a task-specific trusted-scoring architecture.
- `docs/upstream-recognition-plan.md` — local-only follow-up plan for the existing upstream issue/PR; no comment or PR has been sent.
- `templates/python/` — framework-neutral starting point.
- `templates/deep_learning/` — deterministic PyTorch starting point.
- `templates/sensor_fusion/` — robust outlier-rejecting batch estimator.
- `templates/scheduling/` — combinatorial weighted-interval scheduling benchmark with feasibility checks and an exact reference.
- `tasks/` — the sonar-fusion example, a bounded self-improvement task for the Studio budget helper, and generated tasks; run logs are local-only.
- `verification/` — pre-existing seed-result JSON snapshots. Their provenance and applicability to this checkout have not been independently confirmed in this release review; they are not evidence of a model-driven run.

Docker is a host prerequisite, not part of a task archive. The official AlphaEvolve source is not included; pass the path to your separate clone with `--repo /path/to/alphaevolve`.
