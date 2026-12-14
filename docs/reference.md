# Studio reference

One page for the commands, the environment variables they read, and what to do
when something does not behave. The guides in
[`terminal-workbench.md`](terminal-workbench.md) and
[`local-web-workbench.md`](local-web-workbench.md) explain the workflows; this
page lists what exists.

## Commands

`python3` is Python 3.11 or newer, and every command is run from a checkout
unless the table says otherwise. The installed `alphaevolve-studio` command
takes the same arguments as `studio.py`.

### Studio CLI

| Command | What it does |
| --- | --- |
| `studio.py`, `studio.py dashboard`, `studio.py status` | Workspace overview: inventory, recent logs and gate state |
| `studio.py catalog [--kind all\|task\|template] [--json]` | List tasks and templates with their objective and budget |
| `studio.py validate [PATH ...] [--json]` | Validate every task and template, or the given directories. Python is parsed, not executed |
| `studio.py doctor [--repo PATH] [--probe-docker]` | Check Python, PyYAML, the platform, Docker, the upstream checkout and the gate. The gate and `--probe-docker` contact the Docker daemon with a read-only `docker info` |
| `studio.py test` | Run the standard-library regression suite |
| `studio.py solve TASK [--json] [--record] [--db PATH] [--idempotency-key KEY]` | Run the solver declared in `task.yaml`. `--record` writes the run and its scores to the ledger; with `--idempotency-key`, a repeated key replays the recorded run instead of adding one |
| `studio.py council [TASK] [--intent INTENT] [--question TEXT] [--solve] [--prompt-pack] [--json\|--markdown] [--emit json\|toon\|xml] [--record] [--db PATH]` | Deliberate offline as five mindsets, or export a prompt pack for one model |
| `studio.py council [TASK] --model-seats --allow-paid-model-calls [--provider P] [--model M] [--base-url URL] [--api-key-env NAME] [--max-model-calls N]` | Let a model sit in each seat: one provider call per seat, at most five |
| `studio.py council-ingest TRANSCRIPT [--format json\|toon\|xml] [--task TASK] [--db PATH] [--idempotency-key KEY]` | Validate a `studio.council/v1` transcript and archive it |
| `studio.py ledger ACTION [options]` | Read or append ledger records; see the next table |
| `studio.py report TASK [--tail N]` | Show latest-run log metadata. `--tail` prints log lines, which may contain sensitive data |
| `studio.py request-preview TASK [--context PATH] [--json]` | Estimate request size and preview duplicate removal from a context file |
| `studio.py new NAME [--type TYPE] [--dir PATH] [--dry-run]` | Scaffold a task from a template |
| `studio.py run TASK [runner options]` | Hand the task to `run_secure.sh`, which gates it and calls `run_task.py` |

`--intent` is one of `task_review`, `local_solve`, `candidate_execution`,
`architecture_review` and `prompt_pack`. `--type` is discovered from
`templates/`: `deep-learning`, `python`, `scheduling` and `sensor-fusion`.

### Runner options

`studio.py run` and `run_task.py` take these.

| Option | Meaning |
| --- | --- |
| `--repo PATH` | Separate clone of the official AlphaEvolve repository |
| `--dry-run` | Prepare the run without starting Docker, calling a model or running candidate code |
| `--eval-only` | Evaluate the seed only; gated like a live run |
| `--allow-paid-model-calls` | Consent to possible provider charges; not a spending cap |
| `--budget N` | Override `num_llm_calls` from `task.yaml` (1 to 500) |
| `--provider gemini\|openai\|generic-openai\|anthropic\|custom` | Model provider (default `gemini`) |
| `--model M` | Model slug (default: the provider's documented default) |
| `--base-url URL` | Endpoint of an OpenAI-compatible or Anthropic provider; loopback only with `--provider custom` |
| `--api-key-env NAME` | Name of the environment variable that holds the key |
| `--trusted-scoring off\|report\|enforce` | Controller-side rescoring of the seed in the isolation sandbox (default `enforce`; a dry run defaults to `off`) |
| `--eval-timeout S`, `--eval-memory SIZE` | Per-candidate Docker timeout and memory limit |
| `--timeout S` | Whole-run wall-clock limit |
| `--request-context PATH`, `--compact-request-context` | Use a separate context file, optionally with exact duplicates removed |

A dry run runs no candidate code unless `--trusted-scoring` is given; when it is, the last line of the dry run names the sandbox that ran the seed program. A run stays in the terminal's process group, so Ctrl-C stops it.

### Ledger actions

Every action takes `--db PATH` (default: `STUDIO_LEDGER_DB`, then
`.studio/ledger.sqlite3`). Output is JSON.

| Action | Options | What it does |
| --- | --- | --- |
| `stats` | | Row counts, journal mode and boundary of the ledger |
| `servers` | `--server-key KEY` | List registered servers, or fetch one |
| `server-upsert` | `--file FILE` | Register or update a server from a JSON file or stdin (`-`) |
| `runs` | `--server-key`, `--task`, `--run-kind`, `--status`, `--limit` | List runs |
| `run-record` | `--file FILE` | Append a run from a JSON file or stdin |
| `scores` | `--task`, `--metric`, `--trust-tier`, `--subject-id`, `--limit` | List scores |
| `score-record` | `--file FILE` | Append a score from a JSON file or stdin |
| `rankings` | `--task` (required), `--metric`, `--trust-tier`, `--limit` | Ranked scores of one task; tiers are never mixed |
| `score-summary` | `--task` | Summary of the scores of one task |
| `health` | `--server-key KEY` | Run counts by status |
| `councils` | `--task`, `--session-id`, `--transcripts`, `--limit` | Archived council sessions; `--session-id` fetches one with its transcript |

### Other entry points

| Command | What it does |
| --- | --- |
| `evaluation_readiness.py [--repo PATH] [--json] [--require-ready]` | Print the gate state. `--require-ready` exits non-zero unless every gate passes |
| `./run_local_studio.sh [--open\|--no-open]` | Compile and start the web workbench on `STUDIO_HOST:STUDIO_PORT`, and open a browser when one would show up on this machine |
| `./run_java_studio_client.sh URL` | Compile and run the Java REST client against the workbench |
| `run_secure.sh TASK_DIR --repo PATH [runner options]` | Terminal launcher: readiness gate, Docker group re-entry, hidden key prompt, then `run_task.py` |
| `tools/secret_entry_server.py [--host H] [--port P] [--output FILE] [--minutes M] [--open\|--no-open]` | One-shot page for entering a provider key without echoing it |
| `tools/configure_official_runner.sh [CHECKOUT_DIR] [--bashrc]` | Clone or fast-forward the upstream checkout and export `ALPHAEVOLVE_REPO` |
| `tools/ai_style_check.py [--limit N]` | Scan the Markdown for AI-writing markers |
| `studio_platform.py URL [--open\|--no-open] [--wait-for HOST:PORT] [--timeout S]` | Open a local page once its server listens |
| `services/score-service/run_score_service.sh [--h2mem\|--postgres]` | Start the optional Spring score sidecar (needs Maven and JDK 17) |

## Environment variables

### Workspace and gate

| Variable | Read by | What it does | Default |
| --- | --- | --- | --- |
| `ALPHAEVOLVE_STUDIO_ROOT` | every Studio command | The checkout to read tasks, templates and evidence from | the checkout the command runs in |
| `ALPHAEVOLVE_REPO` | `studio.py`, `evaluation_readiness.py`, `run_secure.sh` | Separate official AlphaEvolve checkout | unset; `--repo` overrides it |
| `STUDIO_LEDGER_DB` | ledger commands, the workbench | Ledger file path, or `:memory:` | `.studio/ledger.sqlite3` in the checkout |
| `STUDIO_ADVERSARIAL_EVIDENCE` | `evaluation_readiness.py` | Adversarial evidence report to read | `docs/adversarial-evidence.json` |
| `STUDIO_TRUSTED_SCORING_REPORT` | `run_task.py` | Where to write the pre-flight trusted-scoring report | not written |
| `STUDIO_DIVERGENCE_REPORT` | `run_task.py` | Where the claim-versus-controller divergence log goes | `TASK/runs/latest_divergence.jsonl` |
| `AE_DOCKER_REEXEC` | `run_secure.sh` | Set to `1` by the launcher when it re-enters through `sg docker` | `0` |

### Web workbench

| Variable | Read by | What it does | Default |
| --- | --- | --- | --- |
| `STUDIO_HOST` | `run_local_studio.sh` | Address the server binds | `127.0.0.1` |
| `STUDIO_PORT` | `run_local_studio.sh` | Port the server binds | `8765` |
| `STUDIO_ALLOWED_HOSTS` | the Java server | Extra Host/Origin allowlist entries, comma-separated: exact hosts, `*.suffix` or `.suffix` | `localhost`, `127.0.0.1`, `::1` and the bind host |
| `STUDIO_FRAME_ANCESTORS` | the Java server | Origins allowed to embed the page in a frame | `'none'` |
| `STUDIO_JDK_HOME` | `run_local_studio.sh` | A JDK directory to use when `javac` and `java` are not on `PATH` | unset |
| `JAVA`, `JAVAC` | both launchers | Paths to the Java tools | found on `PATH` |
| `JAVA_HOME` | `run_local_studio.sh` | Last fallback for a JDK | unset |
| `PYTHON_BIN` | both launchers, the Java server | Python interpreter for the helper processes | the checkout's `.venv/bin/python`, then `python3` |
| `PYTHONPATH` | both launchers | The checkout is prepended for the helper processes | inherited |

### Model providers

The first four rows are the keys a live run or a model seat reads. The
remaining rows are written by the runner for the provider adapter it copies
into the temporary upstream tree; you do not set them by hand.

| Variable | What it does | Default |
| --- | --- | --- |
| `GEMINI_API_KEY`, `GOOGLE_API_KEY` | Keys for the default Gemini provider | unset |
| `OPENAI_API_KEY` | Key for the OpenAI provider | unset |
| `ANTHROPIC_API_KEY` | Key for the Anthropic provider | unset |
| `STUDIO_MODEL_API_KEY` | Key for the generic OpenAI-compatible and custom providers | unset |
| `STUDIO_PROVIDER_KIND` | Provider the adapter speaks: `gemini`, `openai`, `generic-openai`, `anthropic`, `custom` | `gemini` |
| `STUDIO_MODEL` | Model slug | `gemini-3.5-flash-lite` |
| `STUDIO_BASE_URL` | Base URL of the endpoint | the provider's default |
| `STUDIO_MODEL_API_KEY_ENV` | Name of the variable that holds the key | the provider's default |
| `STUDIO_MODEL_WEIGHTS` | JSON list of `[model, weight]` pairs | one model, weight 1.0 |

### Score sidecar

| Variable | What it does | Default |
| --- | --- | --- |
| `SCORE_SERVICE_HOST` | Address the sidecar binds | `127.0.0.1` |
| `SCORE_SERVICE_PORT` | Port the sidecar binds | `8081` |
| `SCORE_BOUNDARY` | `local` or `trusted` | `local` |
| `SCORE_H2_PATH` | File-backed H2 database path | unset; the default run creates `./data` |
| `SPRING_DATASOURCE_URL`, `SPRING_DATASOURCE_USERNAME`, `SPRING_DATASOURCE_PASSWORD` | Required by `--postgres` | unset |

### Upstream checkout

| Variable | Read by | What it does | Default |
| --- | --- | --- | --- |
| `ALPHAEVOLVE_UPSTREAM_HOME` | `tools/configure_official_runner.sh` | Directory that holds the `alphaevolve` clone | `$HOME/upstream` |
| `XDG_CONFIG_HOME` | `tools/configure_official_runner.sh` | Base directory of `alphaevolve-studio/env` | `$HOME/.config` |

### Browser

| Variable | Read by | What it does | Default |
| --- | --- | --- | --- |
| `BROWSER` | Python's `webbrowser` | Program used to open a page outside WSL | the platform default |
| `DISPLAY`, `WAYLAND_DISPLAY` | `studio_platform.py` | Show that a display exists; without one no browser is opened | unset |
| `SSH_CONNECTION`, `SSH_TTY`, `SSH_CLIENT` | `studio_platform.py` | Show that the shell is remote; no browser is opened | unset |
| `WSL_DISTRO_NAME`, `WSL_INTEROP` | `studio_platform.py` | Mark a WSL distribution; the Windows browser is opened | unset |

## Troubleshooting

- **`No task/template directories found.`** The command found no checkout, so
  it found no tasks. Run it inside a checkout, or set
  `ALPHAEVOLVE_STUDIO_ROOT` to one.
- **`doctor` lists the trusted scorer and the isolation tests as blocked on a
  machine where they pass.** Same cause: the evidence files were not found
  because the command ran outside the checkout.
- **No browser opens when the workbench starts.** Over SSH, or without a
  display, nothing is opened; the server prints `LISTENING http://…`, which is
  the address to open. Start it with `--open` to force a browser. On WSL the
  page opens in the Windows browser through `wslview`, `cmd.exe` or
  `powershell.exe`; `doctor` says which one it found.
- **`Candidate execution: BLOCKED`.** `python3 evaluation_readiness.py` lists
  the gates that are not satisfied. Two need the host: a Docker daemon this
  user can reach (the gate probes it with a read-only `docker info`) and
  `ALPHAEVOLVE_REPO`. `python3 studio.py doctor --probe-docker` runs the same
  probe on its own.
- **`Docker is not accessible.`** The launcher re-enters through `sg docker`
  when the user is in the `docker` group; otherwise start Docker and add the
  user to that group.
- **`Refusing a live model run without --allow-paid-model-calls`.** A live run
  needs that consent flag. `--dry-run` needs neither Docker nor a key.
- **The key page closed without storing a key.** It closes after `--minutes`
  (30 by default) or after too many wrong entry codes. Start it again.
- **`PyYAML missing; task.yaml schema check skipped`.** Install the one runtime
  dependency: `python3 -m pip install -r requirements-studio.txt`.
- **A task fails validation.** `studio.py validate PATH` prints an `ERROR:` line
  for each missing or invalid field. Without PyYAML only the Python preflight
  runs.
- **On WSL, `doctor` warns about a Windows drive mount.** The checkout is under
  `/mnt/...`; move it into the Linux filesystem. See
  [`windows-wsl.md`](windows-wsl.md).

## Security scanning

- **CodeQL** (`.github/workflows/codeql.yml`) analyses the Python code, the
  Java sources and the workflow files on pushes to `main`, on pull requests and
  weekly.
- **Dependency audit** (`.github/workflows/dependency-audit.yml`) runs
  `pip-audit` on the three requirements files and `npm audit` on
  `tools/a11y` on the same events.
- **Dependabot** (`.github/dependabot.yml`) proposes weekly updates for the
  GitHub Actions, the Python dependencies and the two npm packages under
  `tools/a11y`.

The audit reads the advisory database at run time. To run it locally:

```bash
python3 -m pip install "pip-audit==2.10.1"
python3 -m pip_audit -r requirements-studio.txt -r requirements-dev.txt -r requirements-seats.txt
(cd tools/a11y && npm audit --omit=dev)
```
