# Studio terminal workbench

`studio.py` is the offline-first command surface for AlphaEvolve Studio. It is a thin local workbench around the existing runner; it does not replace the official AlphaEvolve repository or relax the paid-call interlock.

Every command, every environment variable the code reads, and the usual failures are listed in [`reference.md`](reference.md).

## Prerequisites

- Python 3.11 or newer.
- The official AlphaEvolve clone for dry runs; pass it with `--repo` or set `ALPHAEVOLVE_REPO`.
- Docker is an execution prerequisite. `--eval-only` and live candidate runs are blocked until every readiness gate passes; trusted scoring and adversarial isolation now do, so what is left is Docker on the host and a separate AlphaEvolve checkout. The gate probes the local Docker daemon with a read-only `docker info`; the `doctor` command runs the same probe with `--probe-docker`.
- Optional PyYAML for full safe YAML parsing and task-schema checks:

  ```bash
  python3 -m pip install -r requirements-studio.txt
  ```

No package installation is required for the standard-library tests. The CLI does not contact a model provider for dashboard, catalog, doctor, validation, report, scaffolding, or test commands.

## Commands

| Command | Purpose | Executes candidate code? | Calls a model/API? |
|---|---|---:|---:|
| `python3 studio.py` or `dashboard` | Workspace overview and safety reminders | No | No |
| `python3 studio.py catalog [--kind task\|template] [--json]` | Inventory tasks/templates and objectives | No | No |
| `python3 studio.py doctor [--repo PATH] [--probe-docker]` | Check local prerequisites and repository path | No | No |
| `python3 studio.py validate [PATH ...] [--json]` | Validate every task/template or selected directories | No; Python is parsed with AST | No |
| `python3 studio.py new NAME --type TYPE [--dir PATH] [--dry-run]` | Scaffold a named task without overwriting an existing one | No | No |
| `python3 studio.py test` | Run the regression suite | Only trusted test fixtures/templates | No |
| `python3 studio.py report TASK [--tail N]` | Show latest-run log metadata; display content only when requested | No | No |
| `python3 studio.py request-preview TASK [--context PATH] [--json]` | Estimate supplied request size and preview exact duplicate removal from a separate context file | No | No |
| `python3 studio.py solve TASK [--json] [--record] [--db PATH]` | Run a declarative QUBO genetic / local p=1 statevector QAOA / hybrid solver; optionally record run + tiered scores | No; reads `task.yaml` coefficients only | No |
| `python3 studio.py council [TASK] [--intent INTENT] [--solve] [--prompt-pack] [--record]` | Deliberate offline as five Studio mindsets or export a single-model prompt pack | No | No |
| `python3 studio.py council [TASK] [--intent INTENT] [--solve] --model-seats --allow-paid-model-calls [--provider P] [--model M] [--base-url URL] [--api-key-env NAME] [--max-model-calls N]` | Let a model sit in each of the five seats, over the rule-based seats | No | Yes: one provider call per seat, at most 5 |
| `python3 studio.py council-ingest TRANSCRIPT [--task TASK]` | Validate a `studio.council/v1` transcript against framed evidence and live fail-closed readiness, then archive it | No | No |
| `python3 studio.py ledger {stats,servers,server-upsert,runs,run-record,scores,score-record,rankings,score-summary,health,councils}` | Inspect or append provenance-bound observations in `$STUDIO_LEDGER_DB` / `.studio/ledger.sqlite3` | No; local-boundary execution/provider/rescore claims are refused | No |
| `python3 studio.py run TASK [runner options]` | Delegate to `run_secure.sh` and `run_task.py`; dry-run works, candidate execution is fail-closed | Dry-run: no (see below); evaluation/live: currently blocked | No while blocked; later live mode needs explicit consent |

`new --type` is discovered from `templates/`; current choices are `python`, `deep-learning`, `sensor-fusion`, and `scheduling`. Task creation stages files before placing them and refuses to replace an existing destination. It updates the task name and README heading to match the new folder.

For ledger idempotency, trust-tier rankings, QAOA best-vs-expectation recording, and the five-mindset council protocol, see [`ai-council-and-scores.md`](ai-council-and-scores.md).

Model seats are opt-in and terminal-only. `--model-seats` requires `--allow-paid-model-calls`, reads the provider key from the environment variable named by `--api-key-env` or from a hidden prompt, and refuses `--record`; the local ledger does not archive a transcript that records provider calls. What a model seat may and may not do is in [`ai-council-and-scores.md`](ai-council-and-scores.md).

A dry run runs no candidate code. `--trusted-scoring report` or `enforce` is the one thing that changes that: it runs the seed's candidate runner inside the isolation sandbox so the controller can score it, in the namespaces backend or in a Docker container where namespaces are unavailable, and the last line of the dry run says which. `--trusted-scoring off` never scores. A run stays in the terminal's process group, so Ctrl-C stops it; `run_task.py` then exits with status 130.

## Example workflow

```bash
# 1. See the local catalog and verify the official clone.
python3 studio.py catalog
python3 studio.py doctor --repo /path/to/alphaevolve

# 2. Create and statically check a task.
python3 studio.py new schedule_demo --type scheduling
python3 studio.py validate tasks/schedule_demo

# 3. Preview request size and safe context reduction (no writes or provider call).
python3 studio.py request-preview tasks/schedule_demo

# 4. Prepare a no-model run. This does not launch Docker or execute a candidate.
python3 studio.py run tasks/schedule_demo --repo /path/to/alphaevolve --dry-run

# 5. Run no-model local regression tests.
python3 studio.py test

# 6. Inspect log metadata; use --tail only in a trusted terminal.
python3 studio.py report tasks/schedule_demo
```

For repeated use, set the official checkout once:

```bash
export ALPHAEVOLVE_REPO=/path/to/alphaevolve
python3 studio.py run tasks/schedule_demo --dry-run
```

`tools/configure_official_runner.sh --bashrc` does this once: it clones or
fast-forwards the upstream checkout in `~/upstream/alphaevolve`, writes
`export ALPHAEVOLVE_REPO=…` to `~/.config/alphaevolve-studio/env`, and adds one
marked line to `~/.bashrc`. The checkout is outside this repository, so it is
not part of it and has to be created again on another machine.

Both `--eval-only` and live candidate runs are stopped by the readiness gate before Docker access or hidden-key input until the host has Docker and a separate AlphaEvolve checkout. Live runs still require `--allow-paid-model-calls` and the selected provider's key variable. The flag is a consent gate, **not** a spending cap; configure provider-side spending controls separately. The launcher hides interactive key entry but cannot guarantee that upstream runner code will not expose an inherited environment variable. Where there is no terminal to type into, `python3 tools/secret_entry_server.py` serves a one-shot page with a hidden key field and a provider choice; it stores `export NAME='…'` in `~/.config/alphaevolve-studio/secrets.env` (mode 0600), which a shell can `source` so that the launcher finds the variable and skips its prompt. The page opens in a browser when this machine has one; `--no-open` prints the address only.

### Providers other than Gemini

Gemini is still the default. The runner accepts:

```bash
python3 studio.py run tasks/schedule_demo --repo /path/to/alphaevolve --dry-run \
  --provider openai --model gpt-4o-mini            # OPENAI_API_KEY
python3 studio.py run tasks/schedule_demo --repo /path/to/alphaevolve --dry-run \
  --provider anthropic --model claude-3-5-haiku-latest   # ANTHROPIC_API_KEY
python3 studio.py run tasks/schedule_demo --repo /path/to/alphaevolve --dry-run \
  --provider custom --base-url http://127.0.0.1:8080/v1  # local server; loopback allowed only here
```

`--api-key-env NAME` overrides which environment variable is consulted. Studio
accepts only the variable *name*, never a value, in flags, payloads, logs, or
docs. A temporary copy of `components/llm_client.py` is replaced with an
adapter that keeps upstream's `GenAILLMClient` surface (`generate`,
`generate_async`, `get_state`, `set_state`) and speaks OpenAI-compatible,
Anthropic, or Gemini over stdlib HTTP (the official `google-genai` SDK is used
for Gemini when installed). The child process receives a credential-scrubbed
environment, and `run_secure.sh` prompts for the hidden key of the selected
provider strictly after the readiness gate.

## Validation behavior and boundaries

- Python AST preflight checks syntax, one ordered non-empty evolve block, and a top-level `evaluate()` function. It does not import or execute task code on the host.
- If PyYAML is installed, task YAML is loaded with a safe loader that rejects duplicate keys. The validator checks required sections, metric metadata, budget bounds, and module entries. Without PyYAML, the YAML schema check is reported as skipped; Python preflight still runs.
- The scheduling example is a deterministic algorithm benchmark with 16 seeded cases and an exact weighted-interval-scheduling reference. This is an optimization example, not an isolation or security test.
- Request preview counts the supplied objective/contract/code/evaluator/context fields using a rough UTF-8-bytes/4 estimate. It proposes removal of exact duplicate paragraphs from `context` only; it does not summarize or rewrite the task contract, program, protected code, evaluator, or source files. The original request remains the default fallback.
- The runner applies an explicitly selected context only in a temporary upstream prompt copy. `--request-context PATH` uses the original text; adding `--compact-request-context` opts into exact-duplicate removal. The original file is never overwritten. Preview numbers are task-specific estimates, not measured provider-token savings.
- The existing result separator patch remains defense-in-depth. It is bypassable by candidate code that shares the Python process; do not treat candidate-returned scores as adversarially trustworthy. A real score-integrity fix needs task-specific trusted scoring outside the candidate process and Docker integration tests.
- `report` hides log contents by default. Logs can contain sensitive data, so inspect them carefully before copying or sharing.
- The local web/Java REST service supports catalog, scaffold, static validation, and request preview. It exposes no credential fields, rejects unknown credential fields/common key-like patterns, and never launches candidate code; its generic evaluation route returns 423 until readiness gates pass (and stays terminal-only after that).
- The fail-closed interlock covers Studio's supported `run_secure.sh` and `run_task.py` entrypoints. Invoking the separate upstream checkout directly is outside Studio's control and must not be used to bypass the gate.
- No Docker evaluation, candidate run, model call, API spend, source publication, or upstream submission is part of this workbench enhancement.
