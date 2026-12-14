<div align="center">

<img src="docs/assets/logo.svg" alt="" width="104" height="104">

# AlphaEvolve Studio

**Author, validate, and score optimization tasks — locally, with the gate closed by default.**

[![License](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.11%2B-3776AB.svg)](requirements-studio.txt)
[![Java](https://img.shields.io/badge/java-17%2B-007396.svg)](services/score-service)
[![Execution](https://img.shields.io/badge/candidate%20execution-evidence--gated-blue.svg)](evaluation_readiness.py)

[![CI](https://github.com/youssefkaroud/alphaevolve-studio/actions/workflows/offline-checks.yml/badge.svg?branch=main)](https://github.com/youssefkaroud/alphaevolve-studio/actions/workflows/offline-checks.yml)
[![Lint](https://github.com/youssefkaroud/alphaevolve-studio/actions/workflows/lint.yml/badge.svg?branch=main)](https://github.com/youssefkaroud/alphaevolve-studio/actions/workflows/lint.yml)
[![Docker isolation](https://github.com/youssefkaroud/alphaevolve-studio/actions/workflows/adversarial-docker.yml/badge.svg)](https://github.com/youssefkaroud/alphaevolve-studio/actions/workflows/adversarial-docker.yml)
[![Accessibility](https://github.com/youssefkaroud/alphaevolve-studio/actions/workflows/accessibility.yml/badge.svg?branch=main)](https://github.com/youssefkaroud/alphaevolve-studio/actions/workflows/accessibility.yml)

Independent project. Not affiliated with, endorsed by, or maintained by Google DeepMind.

</div>

---

Studio is the workbench around an optimization run: it scaffolds tasks, validates
them, solves the declarative parts, and records every score with its provenance.
It deliberately does **not** execute candidate programs — that path is gated and
stays closed until trusted scoring and adversarial isolation both pass. The
recorded evidence satisfies both; a host supplies Docker and a separate
AlphaEvolve checkout.

```mermaid
flowchart LR
    subgraph authoring["Authoring"]
        A["task.yaml<br/>+ program.py"]:::task
        B["studio.py<br/>scaffold · validate"]:::cli
    end

    subgraph solve["Local solving"]
        C["studio_search<br/>genetic · QAOA · hybrid"]:::solver
        D["QUBO coefficients<br/>(declarative only)"]:::data
    end

    subgraph record["Recording"]
        E["studio_ledger<br/>SQLite · WAL · trust tiers"]:::store
        F["studio_council<br/>advisory deliberation"]:::council
    end

    subgraph serve["Serving"]
        G["studio_api.py<br/>18 stdin→stdout ops"]:::api
        H["LocalStudioServer<br/>/api/v1 · /docs"]:::web
    end

    subgraph gate["Execution gate"]
        I{"evaluation_readiness<br/>executionAllowed"}:::gate
        J["studio_isolation<br/>namespaces · docker"]:::iso
        K["studio_trusted<br/>controller scoring"]:::trust
    end

    A --> B
    B --> D
    D --> C
    C --> E
    B --> E
    F --> E
    E --> G
    G --> H
    H --> I
    I -- "requires" --> J
    I -- "requires" --> K
    K -. "3/3 parity" .-> I
    J -. "14/14 contained" .-> I

    classDef task fill:#1f2937,stroke:#60a5fa,color:#e5e7eb
    classDef cli fill:#1f2937,stroke:#34d399,color:#e5e7eb
    classDef solver fill:#1f2937,stroke:#a78bfa,color:#e5e7eb
    classDef data fill:#111827,stroke:#6b7280,color:#9ca3af
    classDef store fill:#1f2937,stroke:#fbbf24,color:#e5e7eb
    classDef council fill:#1f2937,stroke:#f472b6,color:#e5e7eb
    classDef api fill:#1f2937,stroke:#38bdf8,color:#e5e7eb
    classDef web fill:#1f2937,stroke:#38bdf8,color:#e5e7eb
    classDef gate fill:#374151,stroke:#f9fafb,color:#f9fafb
    classDef iso fill:#1f2937,stroke:#34d399,color:#e5e7eb
    classDef trust fill:#1f2937,stroke:#34d399,color:#e5e7eb
```

The gate is the point. `executionAllowed` turns `true` when all four checks
pass: two are satisfied by the recorded evidence, two by the host — Docker and
the AlphaEvolve checkout. Everything else in the diagram works without them.

## Install

Studio needs Python 3.11+ and a JDK 11+ for the web workbench. There is one
runtime dependency, used for YAML parsing.

```bash
git clone https://github.com/youssefkaroud/alphaevolve-studio.git
cd alphaevolve-studio
python3 -m pip install -r requirements-studio.txt
```

Optional: `python3 -m pip install -e .` puts an `alphaevolve-studio` command on
your `PATH`. It is the same CLI, run from the checkout. `python3 -m pip install
-e ".[dev]"` adds the test, lint and type-check tools.

An installed copy carries the code only. Run the command inside a checkout and
it reads that checkout's tasks, templates and evidence files; set
`ALPHAEVOLVE_STUDIO_ROOT` to a checkout when it is run from somewhere else.
With `uv` the command runs in a temporary environment, with no install step:

```bash
uvx --from git+https://github.com/youssefkaroud/alphaevolve-studio alphaevolve-studio doctor
```

No Maven, no `npm install`, no CDN, no API key, no external database. The optional
Spring sidecar needs JDK 17+ and Maven 3.9+.

### Supported platforms

CI runs the suite on Linux with Python 3.11 and 3.15 and Temurin 17. The CLI,
ledger, and solvers are plain Python. The web workbench needs a JDK 11+ and is
started by Bash scripts. The namespaces isolation backend needs Linux user
namespaces; the Docker backend is the portable path and has run in GitHub
Actions on two Docker Engine versions. On Windows the workbench runs in WSL 2,
from a checkout in the Linux filesystem; [docs/windows-wsl.md](docs/windows-wsl.md)
lists what to install there and what differs. Native Windows and macOS are not
supported.

## Try it

| Command | What happens |
| --- | --- |
| `python3 studio.py` | Terminal dashboard |
| `python3 studio.py catalog` | List tasks and templates |
| `python3 studio.py validate` | Validate every task and template |
| `python3 studio.py solve tasks/interval_scheduling_qaoa` | Run the task's configured solver |
| `python3 examples/tree_of_asterisks/show_tree.py` | Solve a tiny yes/no problem and print the answer as a tree |
| `python3 examples/study_plan/show_plan.py` | Choose which courses to study in three days when the hours are limited |
| `python3 studio.py council tasks/interval_scheduling_qaoa --intent local_solve` | Convene the advisory council |
| `python3 studio.py ledger rankings --task interval_scheduling_qaoa` | Query recorded scores by trust tier |
| `alphaevolve-studio --version` | The same CLI through the installed console script (after `pip install -e .`) |
| `./run_local_studio.sh` | Web workbench on `127.0.0.1:8765`, opened in a browser when this machine has one |

A solve prints what it measured and what it compared it with:

```console
$ python3 studio.py solve tasks/interval_scheduling_qaoa
Local task solver: interval_scheduling_qaoa
==========================================
Problem: interval_scheduling_8_jobs
Method: QAOA p=1
Backend: local statevector simulator (classical CPU)
Objective: 23
Best assignment: 01010101
Selected variables: B, D, F, H
Objective evaluations / shots: 576
Exact classical reference: 23
Exact reference assignments: 01010101
QAOA expected objective at selected angles: 13.969897
Sampled mean objective: 14.396484
…
```

The `solve` command optimizes coefficients declared in `task.yaml` on a local
classical simulator. It does not import `program.py`, call a model provider, or
submit a QPU job.

## What each part does

<table>
<tr><td width="50%" valign="top">

**Task layer**
- `task.yaml` declares the contract
- `templates/` scaffolds new tasks
- `studio.py validate` checks structure and parses code without executing it

**Search**
- `candidate_search: genetic` — tournament selection, elitist replacement
- `solver: genetic | qaoa | hybrid` — optimizes declared QUBO coefficients
- QAOA is a classical statevector simulation, ≤20 variables, p=1

</td><td width="50%" valign="top">

**Provenance**
- Every score carries a trust tier
- Rankings never mix verified with diagnostic results
- Idempotent writes: `200` replay, `409` conflict

**Advisory council**
- Five seats over a shared rubric
- Cross-review by claim ID
- Consensus is always advisory, never a gate
- Optional model seats, terminal only, behind per-run consent

</td></tr>
</table>

## Trust tiers

The ledger refuses to blend results of different quality. This is the whole
reason it exists.

| Tier | Meaning | Ranked |
| :--- | :--- | :---: |
| `exact_classical` | Exhaustive reference | ✅ |
| `trusted_rescore` | Rescored outside the candidate | ✅ |
| `local_simulator` | Classical simulation | diagnostics |
| `classical_heuristic` | Genetic or other heuristic | diagnostics |
| `advisory_council` | Council opinion | audit |
| `untrusted_candidate_claim` | Claimed by a candidate | audit |

## The execution gate

`evaluation_readiness.py` is the single place that decides whether candidate code
may run. It fails closed, and it reads evidence rather than a constant.

| Gate | State | Why |
| :--- | :--- | :--- |
| `trusted-scoring` | **ready** | 3/3 tasks score on the host, exact parity with each in-container evaluator; every in-container claim is compared with the controller during a run |
| `isolation-integration` | **ready** | Docker Engines 29.4.2 and 28.0.4, under cgroup caps, contain all 14 adversarial cases on the pinned jail image; every escape attempt was blocked |
| `docker-runtime` | **ready** when the CLI is on PATH and the daemon answers, `unreachable` when it does not, `missing` without the CLI | The isolation backend runs candidate code in a container under cgroup caps; the gate probes the daemon with a read-only `docker info` |
| `official-runner` | **ready** when `ALPHAEVOLVE_REPO` points at a checkout with `src/run.py`, `not-configured` otherwise | A separate AlphaEvolve checkout outside this repository; `tools/configure_official_runner.sh --bashrc` clones it and exports the variable |

```bash
python3 evaluation_readiness.py      # live state, read from the gates
```

The upstream checkout and the provider key are set up without putting anything
in this repository:

```bash
tools/configure_official_runner.sh --bashrc   # clone upstream into ~/upstream/alphaevolve, export ALPHAEVOLVE_REPO
python3 tools/secret_entry_server.py           # one-shot hidden-input page for a provider key
```

The key page stores `export NAME='…'` in `~/.config/alphaevolve-studio/secrets.env`
(mode 0600), never shows the key again, and closes after the first key it
accepts. `source` that file in a shell and `run_secure.sh` finds the variable
and skips its own prompt.

## Safety model

- **Candidate execution is gated, not assumed.** `--trusted-scoring` defaults to
  `enforce`; a non-dry run refuses to continue when the controller cannot
  confirm a score.
- **A forged score never enters the database.** During a run the evaluator's
  claim is compared with the controller's recomputed score for the seed and for
  every candidate; in `enforce` mode a claim the controller does not confirm is
  rejected and the run exits with status 3.
- **No credentials in the browser or REST layer.** The API has no key field,
  rejects credential headers, and makes no provider calls.
- **Paid model calls need explicit per-run consent** via `--allow-paid-model-calls`.
  That flag is consent, not a spending cap.
- **Keep it on loopback.** The local API is unauthenticated by design.
- **A dry run runs no candidate code.** It checks the wiring and stops. Passing
  `--trusted-scoring report` or `enforce` is what makes it run the seed program,
  and only inside the isolation sandbox.
- **Model seats stay in the terminal.** `council --model-seats` reads the key from
  the environment or a hidden prompt, never from a flag, and the local ledger
  refuses to archive a transcript that records provider calls.

## Tests

```bash
python3 -m pytest tests -q                 # full suite
python3 -m pytest tests -m "not slow" -q   # fast loop
python3 -m unittest discover -s tests      # unittest-compatible runner
```

The CI badge above carries the current status rather than a number that
changes with every test added. Tests that need a JDK skip when none is
installed and run in CI with Temurin 17.

## Repository layout

```
studio.py               CLI and terminal dashboard
evaluation_readiness.py fail-closed execution gate
run_task.py             task runner; enforces trusted scoring
studio_ledger/          provenance store and domain model
studio_council/         advisory deliberation
studio_search/          genetic, QAOA, and hybrid solvers
studio_isolation/       namespace and Docker sandbox backends
studio_trusted/         controller-side scoring and adversarial matrix
studio_aspects/         cross-cutting boundary weaver
studio_codec/           TOON and XML wire formats
studio_providers/       provider selection, key names only
studio_models/          seat clarity benchmark and its corpora
local_studio/           Java web server and browser assets
services/score-service/ optional Spring Boot sidecar
tasks/  templates/      task instances and scaffolding
examples/               small runnable examples
tools/                  helper scripts (runner setup, key page, style check)
postman/                Newman collection for the local REST API
docs/                   design notes, review, and evidence
prototypes/             standalone research demos
```

## Documentation

| Document | Contents |
| :--- | :--- |
| [docs/project-status.md](docs/project-status.md) | Live gate state, scope, limitations |
| [docs/project-review.md](docs/project-review.md) | Verified evidence and open gaps |
| [docs/ai-council-and-scores.md](docs/ai-council-and-scores.md) | Council protocol, trust tiers, surface parity |
| [docs/local-web-workbench.md](docs/local-web-workbench.md) | REST surface and error shapes |
| [docs/reference.md](docs/reference.md) | Every command, every environment variable, troubleshooting |
| [docs/terminal-workbench.md](docs/terminal-workbench.md) | Terminal guide and validation boundaries |
| [docs/windows-wsl.md](docs/windows-wsl.md) | Running on Windows through WSL 2 |
| [docs/score-integrity-root-cause.md](docs/score-integrity-root-cause.md) | Why trusted scoring exists |
| [docs/quantum-genetic-architecture-brief.md](docs/quantum-genetic-architecture-brief.md) | How the search integration fits |
| [ACCESSIBILITY.md](ACCESSIBILITY.md) | Supported environments and known barriers |
| [CHANGELOG.md](CHANGELOG.md) | Release history |

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). Security reports go through
[SECURITY.md](SECURITY.md); participation is covered by
[CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md). Accessibility barriers have their own
[issue template](.github/ISSUE_TEMPLATE/accessibility.yml).

## License

Apache-2.0 — see [LICENSE](LICENSE) and [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
