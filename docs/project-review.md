# Project review: evidence, decisions, and open gaps

**Review date:** 2026-12-08 (evidence [refreshed](#refresh--2026-12-12) on 2026-12-12 and 2026-12-13, and [measured again](#latest-measurement--2026-12-14) on 2026-12-14)  
**Scope:** standalone AlphaEvolve Studio workbench at base `9b9594d` plus the provenance ledger, five-mindset advisory council, live OpenAPI/Swagger contract, rerunnable Postman suite, and optional Spring Boot score sidecar.  
**Boundary:** AlphaEvolve Studio is independent and is **not affiliated with, endorsed by, or maintained by Google DeepMind**. This review is an engineering self-assessment against runnable local checks — not evaluator-security certification, upstream review, or a benchmark study.

**Snapshot:** the figures below are those of 2026-12-08 and are not revised as the suite grows; the live count is whatever CI reports on `main`. The figures measured again on 2026-12-12, and the changes since, are under [Refresh](#refresh--2026-12-12).

**Contents:**

- [Verdict](#verdict)
- [What exists today (single-owner inventory)](#what-exists-today-single-owner-inventory)
- [Verified evidence vs. unverified claims](#verified-evidence-vs-unverified-claims)
- [Refresh — 2026-12-12](#refresh--2026-12-12), ending in [Latest measurement — 2026-12-14](#latest-measurement--2026-12-14)
- [Principles applied → concrete decision changed](#principles-applied--concrete-decision-changed)
- [Principles applied → concrete decision changed by the wire-format and credential work](#principles-applied--concrete-decision-changed-by-the-wire-format-and-credential-work)
- [Necessary, not necessary, optional, and gaps](#necessary-not-necessary-optional-and-gaps)
- [Rerunnable reviewer checklist](#rerunnable-reviewer-checklist)

## Verdict

**`approve_local` for offline use** (task authoring/scaffolding, static validation, request-size preview, bounded declarative QUBO solving, advisory council deliberation/prompt packs, and trust-tiered observation recording).

**`blocked` for candidate-program evolution on this host.** [`evaluation_readiness.py`](../evaluation_readiness.py)
still returns `executionAllowed: false` because one gate remains unmet:
`docker-runtime` (no Docker on this host). The `official-runner` checkout is
configured, outside this repository.

Gate 1 (`trusted-scoring`) is **open** as of 2026-12-08, on the strength of a
documented evidence chain rather than a threshold edit: all 3 tasks score on the
host, each reproduces its in-container evaluator to the last digit, and the
14-case adversarial matrix passes.

Gate 2 (`isolation-integration`) is **open** as of 2026-12-13, on the two Docker
reports committed at [`docs/adversarial-evidence.json`](adversarial-evidence.json)
and [`docs/adversarial-evidence-ubuntu-24.04.json`](adversarial-evidence-ubuntu-24.04.json):
all nine escape attempts blocked and 14 of 14 cases safe on the `docker` backend
under cgroup limits, on Docker Engine 29.4.2 and on Docker Engine 28.0.4, both on
the jail image the code pins. `DOCKER_ADVERSARIAL_INTEGRATION_PASSED` is `True`.

Opening gate 1 does **not** permit candidate execution. Local QUBO `solve` runs
only coefficients declared in `task.yaml` on classical CPU; it neither imports nor
executes `program.py`.

## What exists today (single-owner inventory)

| Concern | Authoritative owner | Adapters / consumers |
| --- | --- | --- |
| Candidate-execution readiness | [`evaluation_readiness.py`](../evaluation_readiness.py) | `studio.py run`, `run_secure.sh`, `GET /api/v1/readiness`, council framing & `safety` re-assertion |
| Task & template contract | `task.yaml` + [`studio.py`](../studio.py) (`validate_task_directory`) + [`studio_search/config.py`](../studio_search/config.py) | CLI `catalog` / `validate` / `new`, workbench `/catalog` / `/tasks` / `/tasks/validate` |
| Declarative search config | `task.yaml` `studio_search` block | [`studio_search/`](../studio_search/) QUBO solvers (`genetic`, `qaoa-statevector-p1`, `hybrid-genetic+qaoa`); [`run_task.py`](../run_task.py) temporary-copy tournament/elitist population patch |
| Request compaction | [`request_optimizer.py`](../request_optimizer.py) | CLI `request-preview`, `run_secure.sh --compact-request-context`, `POST /api/v1/requests/preview` |
| Terminal live-run wrapper | [`run_secure.sh`](../run_secure.sh) | Hidden entry for the selected provider's key + per-run `--allow-paid-model-calls` (not a spending cap); never reachable from browser/REST |
| Cross-cutting boundaries | [`studio_aspects/`](../studio_aspects/) (`core.py` weaver, `aspects.py` advice, `credentials.py` rule set) | One join-point per concern: readiness, credential/command rejection, payload budget, canonical provenance digest, timing; `aspects.describe` exposes the registry |
| Wire codecs | [`studio_codec/`](../studio_codec/) (`toon.py`, `xml_backbone.py`) | Additive `text/toon` / `application/xml` views over canonical JSON for prompt packs and transcript ingest; decoded once at the boundary |
| Model provider selection | [`studio_providers/`](../studio_providers/) | `run_task.py` / `run_secure.sh` flags; temporary upstream `components/llm_client.py` adapter; key *names* only, scrubbed child env |
| Score/run/server/council domain | [`studio_ledger/domain.py`](../studio_ledger/domain.py) + [`schema.sql`](../studio_ledger/schema.sql) | [`LedgerStore`](../studio_ledger/store.py), CLI `ledger` / `solve --record` / `council --record`, [`studio_api.py`](../studio_api.py) behind Java REST; parity-checked against [`services/score-service/`](../services/score-service/) |
| Advisory deliberation | [`studio_council/`](../studio_council/) | CLI `council` (model seats terminal-only) / `council-ingest`, REST `/council/deliberations`, `/council/prompt-pack`, `/council/transcripts`, `/council/sessions` |
| HTTP contract & docs | [`local_studio/web/openapi.yaml`](../local_studio/web/openapi.yaml) | Vendored Swagger UI at `/docs`; live response-schema checks in [`tests/test_openapi_contract.py`](../tests/test_openapi_contract.py); [`postman/`](../postman/) Newman workflow |
| Research demos | [`prototypes/genetic_quantum/`](../prototypes/genetic_quantum/) | Separate XOR neuroevolution and Max-Cut `p=1` statevector demos; not wired into task execution |

## Verified evidence vs. unverified claims

All results below are from commands actually executed on 2026-12-08 (Python suite **324 under pytest / 327 under unittest**, wire-format suite **15/15**, Newman **21/21 requests, 72/72 assertions twice**, against the collection as it was that day): Python/Java-workbench checks ran in the authoring workspace (Python 3.11 `.venv` with `requirements-studio.txt`; `/tmp/jdk-full` providing `javac`/`java`), and `mvn verify` ran in GitHub Actions because Maven Central was unreachable from this sandbox. The same checks measured again on 2026-12-14 are under [Latest measurement — 2026-12-14](#latest-measurement--2026-12-14).

| Check | Observed result | What it proves | What it does **not** prove |
| --- | --- | --- | --- |
| `pytest tests` and `python -m unittest discover -s tests` (JDK on `PATH`) | **324 tests pass under pytest, 327 under unittest, 0 failures** (~36 s; 217 subtests). The sandbox and live-server tests are marked `slow`/`isolation`/`live_server`, so `pytest -m "not slow"` gives a 12 s loop. | Stdlib domain/store, CLI, council, both wire codecs, aspect weaver, provider registry, Java REST + client, live OAS subset validation, parser patch model, sidecar parity + real `JavacTask.parse()` syntax check all pass | Docker container isolation; Spring dependency resolution (covered by CI job below) |
| `tests/test_council_wire_formats.py` | **15/15 OK** | JSON/TOON/XML pack views decode to the same object; CLI `--emit`/`--format`; `council-ingest` from stdin in all three; `format:toon` bridge; malformed alternate body → `415 unsupported_media_type`; Java `text/toon` ingest 201 and `text/plain` 415; all three validated transcripts converge on one canonical content key | Third-party TOON interoperability; non-Python decode paths |
| `tests/test_toon_codec.py` | **22/22 OK** + 400-case randomized round-trip | TOON encoder/decoder limits, escapes, strict errors, and float typing (`1.0`/`0.0`/`-0.0` distinct from `1`/`0`) hold | Formal spec conformance suite from the reference implementation |
| `test_openapi_contract` + `test_local_studio_api` | **18/18 OK** against a live compiled `LocalStudioServer` on an ephemeral loopback port and temp `STUDIO_LEDGER_DB` | Served JSON responses conform to declared OAS 3.0 schemas (including `allOf` claim extension and `SolutionMethod` labels); credential/Host/Origin/423 boundaries hold | Full JSON Schema / OAS conformance suite beyond the tested subset; production hardening |
| Redocly `@redocly/cli@2.87.0 lint --extends minimal --skip-rule operation-2xx-response local_studio/web/openapi.yaml` | **Valid, 0 warnings, 0 errors** | Static OAS structure, refs (no illegal `$ref` siblings), and enum/nullable shapes are consistent | Live runtime behavior (covered by contract + Newman runs) |
| Newman `6.2.1` against `./run_local_studio.sh` on `127.0.0.1:8765`, temp DB, run **twice on the same DB** | **21/21 requests, 72/72 assertions, 0 failures** on both runs (~84 ms avg). That was the collection as it stood on 2026-12-08; the file now holds 21 requests, 52 test blocks and 108 assertions (`tests/test_postman_collection.py`). This sandbox has not re-run it, because it needs the compiled server; the `tests` job of [`.github/workflows/offline-checks.yml`](../.github/workflows/offline-checks.yml) runs Newman `6.2.1` against that server on every push to `main` and every pull request | End-to-end workflow works and is rerunnable: server upsert, 422 gate refusal, idempotent replay + 409 conflict, real QAOA solve + 3 score rows, tier-isolated rankings, quarantined untrusted claim, `candidate_execution` veto, 422 transcript gate escalation, prompt pack + TOON/XML views, `text/toon` transcript decode, `/docs` CSP/assets | Load percentiles; multi-user concurrency beyond tested WAL/idempotency cases |
| `studio.py validate` | **7/7** tasks/templates pass | Static AST + schema/config checks pass | Executing candidate programs |
| `studio.py solve tasks/interval_scheduling_qaoa --json` | `01010101` (`B,D,F,H`), best objective `23.0` = exact `23.0` (gap `0.0`); analytic expectation `13.96989682411619`; sampled mean `14.396484375` (1,024 shots; 576 grid evaluations) | Deterministic local `p=1` classical CPU simulator wiring and exact-reference comparison work on an 8-variable fixture | Expected QAOA quality equal to best-of-shots; multi-seed distributions; speedup; QPU behavior; quantum advantage |
| `test_score_service_parity` | **9/9 OK** | Sidecar enums, `TrustTier` flags/descriptions, regexes, limits, DTO field sets, `V1` DDL vs SQLite DDL (CHECK/FK/indexes/view), JPA `@Column(length)` ↔ `VARCHAR(n)`, secret-free fail-closed config, , credential-body-advice wiring, and Java syntax all match | Actual Hibernate/Flyway/springdoc bytecode linkage (requires Maven jars) |
| CI failure readability (blocked log host) | [`.github/scripts/ci_diagnose.sh`](../.github/scripts/ci_diagnose.sh), [`publish_failure_output.py`](../.github/scripts/publish_failure_output.py), probe run [`48184235206`](https://github.com/youssefkaroud/alphaevolve-studio/actions/runs/48184235206) | **PASS** — a run with a deliberately failing test surfaced `FAILED ... AssertionError: PROBE-MARKER-31337` as an annotation served by `api.github.com`, while a *forged* `::error::` printed by the same test was absent | Raw job logs are served from `*.blob.core.windows.net`, which some networks block (`api.github.com` 200 vs blob TLS `rc=35` / DNS `rc=6`); annotations and step summaries remain reachable, so failing steps publish there. Streaming steps defuse `::` prefixes so log text cannot issue workflow commands | Not a substitute for full logs: the annotation carries the punchline and a bounded tail, not the complete log |
| `mvn -B -f services/score-service/pom.xml verify` (CI job `score-service`, Temurin 17, Actions run [`48117987427`](https://github.com/youssefkaroud/alphaevolve-studio/actions/runs/48117987427)) | **PASS** — 22 JUnit tests, 0 failures/skips (`ScoreServiceApiTest` 11, `TrustedBoundaryGateTest` 1, `ApprovedTrustedBoundaryTest` 2, `PayloadGuardTest` 5, `RequestBoundaryFilterTest` 3); Flyway `V1` + Hibernate `ddl-auto: validate` on H2 PostgreSQL mode + `/v3/api-docs` checks green | Real Spring/Jackson/Hibernate/Flyway/springdoc classpath compiles and boots; entity↔migration lengths/types validate; idempotency/conflict, trust-tier quarantine, gate refusal, strict coercions, body/parser limits, and safe error shapes hold | Live PostgreSQL/Supabase connectivity, pooler behavior, and failover/performance |

## Refresh — 2026-12-12

The table above is the snapshot of 2026-12-08 and is left as it was. What follows was run again on 2026-12-12, on the day `main` reached `c1a545b` (the merge of #19), in a Python 3.11 `.venv` with `requirements-studio.txt`, pytest 9.2.0, ruff 0.17.7 and mypy 2.4.1. This sandbox has no JDK, so every row that needs the compiled Java server was not re-measured here and says so; the workflow that runs them is green on `main`.

| Check | Observed on 2026-12-12 | Against 2026-12-08 |
| --- | --- | --- |
| `pytest tests -q` | **489 passed, 23 skipped** (17 need a JDK, 5 need `torch`, 1 needs `ALPHAEVOLVE_REPO`), 811 subtests, 40.6 s. `pytest -m "not slow"`: 445 passed, 22 skipped, 45 deselected, 17.4 s | 324 → 489 tests |
| `python -m unittest discover -s tests` | **473 tests, OK** (22 skipped), 23.3 s | 327 → 473 |
| `tests/test_council_wire_formats.py` | 14 passed, 1 skipped (the Java `text/toon` ingest needs a JDK) | 15/15 with a JDK |
| `tests/test_toon_codec.py` | 22 passed, 17 subtests | 22/22 |
| `tests/test_score_service_parity.py` | 8 passed, 1 skipped (the `JavacTask.parse()` check needs a JDK) | 9/9 with a JDK |
| `test_openapi_contract` + `test_local_studio_api` | 5 passed, 15 skipped: the live compiled server did not run here | 18/18 with a JDK |
| Redocly `@redocly/cli@2.87.0 lint --extends minimal --skip-rule operation-2xx-response local_studio/web/openapi.yaml` | **Valid, 0 warnings, 0 errors** | unchanged |
| Newman `6.2.1` | **Not run here**: it drives the compiled Java server, and this sandbox has no JDK | the 2026-12-08 run (72 assertions that day); the collection now holds 21 requests, 52 test blocks and 108 assertions, and `.github/workflows/offline-checks.yml` runs Newman against the compiled server on every push to `main` and every pull request |
| `studio.py validate` | **7/7** tasks/templates pass | unchanged |
| `studio.py solve tasks/interval_scheduling_qaoa --json` | `01010101` (`B,D,F,H`), best objective `23.0`; analytic expectation `13.96989682411619`; sampled mean `14.396484375`; 576 grid evaluations | identical |
| `evaluation_readiness.py --json` | `executionAllowed: false`; `trusted-scoring` ready, `isolation-integration` blocked, `docker-runtime` missing, `official-runner` not configured | unchanged on 2026-12-08; `isolation-integration` opened on 2026-12-13, as the paragraphs below describe, and the reading of 2026-12-14 is under [Latest measurement — 2026-12-14](#latest-measurement--2026-12-14) |
| `ruff check .` and `mypy` | clean (46 source files) | — |
| `mvn -B -f services/score-service/pom.xml verify` | not run here; the `score-service` job passed on `main` in run [`49006600666`](https://github.com/youssefkaroud/alphaevolve-studio/actions/runs/49006600666) | 22 JUnit tests in run `48117987427` |

After the search change later the same day (merged as #20, with the Docker and gate work as #21): `pytest tests -q` was **508 passed and 23 skipped** with 830 subtests, `python -m unittest discover -s tests` was **492 tests, OK** (22 skipped), and `ruff check .` and `mypy` were clean. `studio.py solve tasks/interval_scheduling_qaoa --json` gives the same bitstring, objective, angles and sampled mean as the row above.

After the isolation gate opened on 2026-12-13: `evaluation_readiness.py --json` reports `trusted-scoring` ready, `isolation-integration` ready (the Docker report), `docker-runtime` missing, `official-runner` not configured and `executionAllowed: false`.

After the second Docker Engine and the official-runner checkout (same day): `isolation-integration` is ready on both committed reports and names both engines and the jail image in its detail, `official-runner` is ready in a shell that sources `~/.config/alphaevolve-studio/env`, `docker-runtime` is still missing and `executionAllowed` is still false.

After the model seats and the ledger fix (2026-12-13): `pytest tests -q` is **570 passed, 23 skipped** with 854 subtests (50 s); `python -m unittest discover -s tests` is **554 tests, OK** (22 skipped); `ruff check .`, `ruff format --check .` and `mypy` are clean (47 source files). The council's model seats are covered by `tests/test_council_model_seats.py` with a fake provider client; no live provider call was made from this sandbox. The local ledger now declines to archive a transcript that records provider calls, where it used to store a run that said none were made.


Three smaller questions were settled by running them:

- **`cache_dir` in `pytest.ini` is registered.** pytest's cache provider registers the option in every version the project supports (`pytest>=8,<10`); `pytest tests` raises no warning, and the option is in the parser's table under pytest 9.2.0. `Unknown config option: cache_dir` appears only when that plugin is switched off with `-p no:cacheprovider`, which nothing in the repository does. No change was made.
- **`ruff format` is enforced, and a blanket reformat was not free.** On 2026-12-13 `ruff format` reformatted 76 of 144 files (+755/−930 lines), and the lint workflow now runs `ruff format --check .` after `ruff check`. It touches no Markdown, so the seat benchmark's excerpts stay pinned to their documents. The formatter puts two blank lines before `# EVOLVE-BLOCK-END` in the task programs, and five tests in `tests/test_task_scorers.py` rigged a candidate by exact text that included that marker; `_rig_interval` now replaces the candidate's return statement alone. The linter and the formatter are both gates.
- **The wider ruff families are not enabled.** `pyproject.toml` selects E4, E7, E9, F, W, I, UP and C4, and `ruff check .` reports nothing with that selection. Adding the families the file's comment names (`ruff check . --extend-select B,SIM,RUF,E501`) reports 206 findings on 2026-12-14, 97 of them auto-fixable, in 71 files: 90 lines over 120 characters, 30 unused `noqa` directives, 24 `zip()` calls without `strict=`, 10 nested `with` statements and 52 others. They stay off until each is fixed or excluded.

The seat clarity benchmark (`studio_models/`) was added after this review and is not in the table above. It runs in GitHub Actions, and its results are in [`CHANGELOG.md`](../CHANGELOG.md). Its `fewshot` protocol, which had not been measured on the revised benchmark, was measured on 2026-12-13 together with `direct`, `explain` and `quote`; the numbers are in `CHANGELOG.md`.

### Latest measurement — 2026-12-14

Measured on 2026-12-14 on the branch of pull request #25 at `ec40028`, in a Python 3.11.2 `.venv` with `requirements-studio.txt`, pytest 9.2.0, ruff 0.17.7 and mypy 2.4.1. This sandbox has no JDK and no Docker, so the rows that need the compiled server were not measured here. The growth since 2026-12-13 is the readiness, credential, version, Postman and idempotency work listed in [`CHANGELOG.md`](../CHANGELOG.md).

| Check | Observed on 2026-12-14 | Against 2026-12-13 |
| --- | --- | --- |
| `pytest tests -q` | **657 passed, 23 skipped**, 911 subtests, 51 s | 570 → 657 |
| `python -m unittest discover -s tests` | **641 tests, OK** (22 skipped), 30 s | 554 → 641 |
| `ruff check .`, `ruff format --check .`, `mypy` | clean (49 source files; 158 files formatted) | 47 source files |
| `studio.py validate` | **7/7** tasks/templates pass | unchanged |
| `evaluation_readiness.py --json` | `executionAllowed: false`; `trusted-scoring` ready, `isolation-integration` ready, `docker-runtime` missing, `official-runner` not-configured; `dockerDaemonProbed: false` | unchanged; the gate now probes the daemon and always lists `official-runner` |
| Rows that need the compiled Java server | not run here; the pull request's checks, which include the live REST contract, Newman and Redocly, were green at `d2d089e` | — |

The dev-requirements change of the same day adds one packaging test, so the branch reports 658 passed under pytest and 642 tests under unittest after it.

## Principles applied → concrete decision changed

Adapted from [`backnotprop/pstack`](https://github.com/backnotprop/pstack) (MIT, © 2026 Lauren Tan) plus three Studio invariants; full definitions live in [`studio_council/principles.py`](../studio_council/principles.py). Each citation below names resolvable evidence and the decision it changed.

| Principle | Evidence | Decision changed |
| --- | --- | --- |
| `model-the-domain` | `studio_ledger/domain.py`, `schema.sql`, `TrustTier.java`, `V1__studio_score_ledger.sql` | Encode trust tiers, run states, and council enums once as explicit domain rules + DB CHECKs rather than scattered booleans; make Java enum wire names identical and parity-tested |
| `laziness-protocol` | `studio_api.py`, `LocalStudioServer.java`, `run_local_studio.sh` | Bridge Java REST to the existing Python normalizers/store over one stdin→stdout helper per request instead of re-implementing validation in Java 11 |
| `subtract-before-you-add` | `run_local_studio.sh`, `local_studio/web/swagger/vendor/PROVENANCE.json`, `services/score-service/` | Keep default startup JDK + stdlib Python with SQLite WAL; vendor only the 3 runtime Swagger files needed by `BaseLayout` (no CDN, OAuth preset, or npm install); keep Spring Boot optional |
| `boundary-discipline` | `LocalStudioServer.java`, `studio_api.py`, `RequestBoundaryFilter.java`, `CredentialBodyGuardAdvice.java`, `QueryGuard.java` | Reject credential headers first, cap body/query/parser sizes, disable Jackson scalar coercions (`"workVerified":"true"`, `"durationMs":12.5`), resolve task paths under `tasks/`, and keep pure domain checks inside |
| `fix-root-causes` | `docs/score-integrity-root-cause.md`, `evaluation_readiness.py`, `TRUST_TIER_RULES` | Treat candidate-claimed scores as `untrusted_candidate_claim` (non-rankable) and keep `trusted_rescore` + execution refused until independent controller-side rescoring and adversarial isolation actually pass; delimiter patch stays defense-in-depth |
| `fail-closed-execution` | `evaluation_readiness.py`, `ScoreBoundaryProperties.java`, `studio_council/engine.py:validate_transcript` | Missing evidence never counts as a pass: even `SCORE_BOUNDARY=trusted` requires both readiness flags; transcript ingest overwrites `safety` from live readiness and forces closed-gate `candidate_execution` to `blocked` |
| `trusted-score-provenance` | `studio_ledger/store.py:rank_scores`, `V1` view `model_score_rankings`, `LedgerService.rankScores` | Partition rankings by `(task, metric, trust_tier)` and quarantine `advisory_council` / `untrusted_candidate_claim`; require `candidateSha256` for candidates and `scorerSha256` for `trusted_rescore` |
| `explain-the-number` | `studio.py:_compute_solve_bundle`, `store.py:_health_for`, `ServiceRunRepository.RunAggregate` | Store QAOA best objective (`23.0`) separately from analytic expectation (`≈13.97`); attach `sampleCount`/`runCount`, spread, limiter, and `workVerified`; label health latency as observed min/mean/max, not percentiles |
| `classical-simulation-honesty` | `studio_search/qubo.py`, `V1` `CHECK (quantum_hardware_used = FALSE)` | Persist `backend` as local classical CPU and reject `quantumHardwareUsed=true` at both service and DB layers; keep `p=1`, ≤20-variable limits explicit |
| `make-operations-idempotent` | `store.py:_check_replay`, `IdempotentWriter.java`, Newman replay + 409 steps | Normalize then digest content; identical retry returns original ID (`idempotentReplay: true`), conflicting reuse returns `409`, and concurrent first inserts settle against `UNIQUE(idempotency_key)` |
| `separate-before-serializing-shared-state` | `StudioServerHarness`, `.github/workflows/offline-checks.yml`, `store.py` WAL + `0600`/`0700` | Isolate test/smoke databases via `STUDIO_LEDGER_DB` (leaving `.studio/` untouched) and serialize writes in short WAL transactions with FK checks rather than shared mutable process state |
| `prove-it-works` | `tests/test_openapi_contract.py` live server tests, Newman ×2, `test_studio_council.py`, `test_studio_ledger.py`, CI `mvn verify` runs `48115752261`→`48117987427` | Fixed issues only real execution exposed: `additionalProperties: false` on `CouncilClaim` breaking `allOf` seated claims; order-dependent zero-count test assumptions; `SolutionMethod` (`qaoa-statevector-p1`) vs config `SolverMethod` (`qaoa`); `StreamReadException` package (`com.fasterxml.jackson.core.exc`); record `@AssertTrue` surfacing as `FieldError` (mapped to 422); springdoc final-spec component registration; unknown-length mock wrapping; and a mismatch-test fixture that had dropped the body key |
| `test-behavior-not-implementation` | `test_local_studio_api.py`, `test_openapi_contract.py`, `ScoreServiceApiTest.java` | Assert HTTP status/`{error, code}`, persisted counts, replay/conflict outcomes, and quarantine behavior across refactors rather than private helper internals |
| `encode-lessons-in-structure` | `test_score_service_parity.py`, `test_openapi_contract.py`, Bean Validation `@AssertTrue` + SQL `CHECK`s | Turn enum drift, regex drift, DTO field drift, `VARCHAR(n)` vs `@Column(length)` mismatch, `$ref` siblings, and vendored-asset edits into automated failures |
| `build-the-lever` | `postman/AlphaEvolve-Studio-Local.postman_collection.json`, `/docs`, `run_score_service.sh`, CI `score-service` job | Give reviewers one-command rerunnable levers: Newman collection (fixed replay keys), offline interactive Swagger UI, sidecar launcher with strict profile/env checks, and non-skippable Surefire config |

## Principles applied → concrete decision changed by the wire-format and credential work

The table above cites evidence for each principle; this one lists what the TOON/XML wire formats and the single credential rule set changed.

| Principle | Change made |
| --- | --- |
| `boundary-discipline` | Credential/command rejection, payload budgets, and wire decoding happen once at the CLI/REST/aspect boundary; handlers receive narrowed data. |
| `laziness-protocol` | No new runtime dependency: TOON/XML codecs, the aspect weaver, and the provider clients are stdlib-only, and the Spring sidecar gained no AOP starter. |
| `subtract-before-you-add` | One credential rule set replaced four drifting copies; `studio_aspects/credentials.py` is the single source with parity tests against Java. |
| `prove-it-works` | TOON/XML claim "same transcript, same digest" is proven by an end-to-end CLI test into one SQLite ledger, not by inspection. |
| `explain-the-number` | The changelog and this review report exact counts (324 tests, 21 requests, 72 assertions in the 2026-12-08 Newman run) and name what stayed unrun. |
| `fail-closed-execution` | Wire-format support touched no gate: `423`, `executionAllowed: false`, and advisory `consensusIsAdvisory: true` are asserted in the wire suite. |

## Necessary, not necessary, optional, and gaps

### Necessary now (done in this change)

- Provenance-bound, tier-isolated recording for servers, runs, scores, health rollups, and advisory council sessions across CLI and local REST, with idempotent retry/conflict semantics.
- Deterministic offline five-mindset review plus a single-model prompt pack and guarded transcript ingest that cannot escalate gates.
- Served OAS 3.0.3 contract + offline `/docs` UI, live response-schema tests, and a rerunnable 21-request, 108-assertion Postman/Newman workflow.
- Parity-checked Spring Boot sidecar with Flyway `V1`, Hibernate `validate`, fail-closed boundary flags, bounded parsing/streaming, and safe `{error, code}` handling.
- Lossless JSON ⇄ TOON v4.4 ⇄ XML round-trips over the council prompt pack and transcript, including identical canonical SHA-256 digests and a documented integral-float deviation in TOON.
- One credential/secrets rule set shared by the ledger domain, request optimizer, runner, shell launchers, and the mirrored Spring `PayloadGuard`, enforced once per boundary by the `studio_aspects` weaver.
- Provider-agnostic model client (Gemini default, OpenAI-compatible, Anthropic, loopback custom) with key *names* only in flags and a credential-scrubbed child environment.

### Not necessary (explicitly rejected scope)

- Making Spring Boot, PostgreSQL, Docker, Maven, npm install, or a CDN mandatory for local Studio startup.
- Adding a browser/REST candidate-evolution launcher, API-key input, or provider proxy.
- Adding AST-level source crossover/mutation, `p>1` circuit search, or QPU adapters without measured evidence that current selection or `p=1` bounds are the limiter.
- Adding a Spring AOP starter to the sidecar: its credential guard is wired as `RequestBodyAdviceAdapter` + filter, so the starter would be an unused dependency.
- Making TOON or XML the canonical or default transport: both are additive views over canonical JSON, which stays the digest and storage format.
- Re-encoding binary or control-character payloads into the XML backbone; such bodies return a decode error and stay available in JSON/TOON.
- Treating council consensus as a benchmark score, or tuning genetic population/tournament/elite settings without paired-seed spread data.

### Optional next (only with new evidence)

- Boot the `postgres` profile against a live database (direct/session Flyway URL + transaction pooler `prepareThreshold=0`) on a host with a JDK. The migration and its constraints were run on a disposable Supabase project on 2026-12-12; the application itself has not been booted against PostgreSQL.
- Workbench registration of `spring_score_service` health metadata when a user runs both processes locally.
- Multi-seed (`>=5` paired seeds) genetic selection comparisons on tasks demonstrating stagnation, keeping evaluation budgets equal.

### Open gaps / risks (not passes)

1. **Trusted task scorer — open.** Generic upstream `evaluate() -> scores` over shared container stdout remains forgeable by adversarial candidate code; fixing it requires task-level data-return contracts and controller-side rescoring, plus the acceptance attacks in [`score-integrity-root-cause.md`](score-integrity-root-cause.md).
2. **Adversarial isolation integration — closed 2026-12-13.** `DOCKER_ADVERSARIAL_INTEGRATION_PASSED` is `True`, on the maintainer's decision. Two Docker-backed runs passed in GitHub Actions on 2026-12-12: [`49016332634`](https://github.com/youssefkaroud/alphaevolve-studio/actions/runs/49016332634) on commit `07a75e0` and [`49027959295`](https://github.com/youssefkaroud/alphaevolve-studio/actions/runs/49027959295) on `d829c14`, each with all nine escape attempts blocked and 14 of 14 cases safe on the `docker` backend under cgroup limits (jail image `python@sha256:7032841967d07aa3353905945dc186901c89b6b319c61425f4439f677a4a8a34`, Docker server 29.4.2; the jail's own `/tmp` stayed writable, as intended). The committed reports are now those of run [`49085860097`](https://github.com/youssefkaroud/alphaevolve-studio/actions/runs/49085860097) on `0359d9e`, which ran the matrix on two runner images: `ubuntu-latest` (Ubuntu 26.04.1, kernel 7.0.0-1020-azure, Docker Engine 29.4.2) and `ubuntu-24.04` (Ubuntu 24.04.5, kernel 7.0.0-1018-aws, Docker Engine 28.0.4). Both used the pinned jail image, both had all nine escape attempts blocked and 14 of 14 cases safe under cgroup limits, and both reports are committed: `docs/adversarial-evidence.json` and `docs/adversarial-evidence-ubuntu-24.04.json`. The gate reads both and closes if either is missing, unsafe, on another backend, or was produced with another jail image. The namespaces report of this host is kept as `docs/adversarial-evidence-namespaces.json` and is not read by the gate. The runs could not happen in this workspace, which has no Docker; `.github/workflows/adversarial-docker.yml` repeats them on every change to the isolation code. They do not establish that any other Docker or kernel version, or a differently configured daemon, contains the same attacks.
3. **Sidecar external-database verification — H2 verified in CI; the migration verified on live PostgreSQL, the application not booted against it.** `mvn verify` passed in GitHub Actions run [`48117987427`](https://github.com/youssefkaroud/alphaevolve-studio/actions/runs/48117987427) (22 JUnit tests; Flyway `V1` + Hibernate `validate` on H2 PostgreSQL mode), after earlier CI runs caught real compile/validation/spec-registration issues that local parity + javac parsing could not. On 2026-12-12 `V1__studio_score_ledger.sql` was applied to a disposable Supabase project (PostgreSQL 17.12, free tier, deleted the same day) and the schema and its constraints were checked with SQL: the column types and lengths, 16 indexes, 25 check constraints, 3 foreign keys, the error codes for bad enum values, duplicates, unknown keys and over-long strings, and the ranking view's order. The `postgres` profile has not been booted against PostgreSQL (no JDK in this sandbox, and the Supabase connector returns no connection string), so Flyway's own migration run, Hibernate `validate` and transaction-pooler behavior remain untested.
4. **QAOA / genetic generalization — measured on generated problems only.** The 8-variable scheduling fixture checks correctness against exact enumeration on one deterministic run. On 2026-12-12 the default search was measured with three seeds on generated problems of 1000 and 5000 variables (chains, 3-regular MaxCut, random sparse QUBOs) and the p=1 simulator at 12 to 20 variables; the numbers are in [`CHANGELOG.md`](../CHANGELOG.md). That is a comparison of two classical programs on generated instances: it establishes no speedup, scaling law or quantum advantage, and no task in this repository has a problem of that size.
5. **Request-compaction aspirations — unbenchmarked.** Bytes/4 remains a rough size estimate; 90% token reduction / 60% fewer steps / 2× speed remain unproven aspirations, and original context stays the default.
6. **Alternate wire formats are Python-side only — open.** `text/toon`/`application/xml` decode through the single Python codec bridge, so the Java facade is a transport, not a second implementation; JSON is the only format it parses itself. Round-trip and digest equality are tested (15 wire-format tests), but no third-party TOON implementation is used as an oracle.
7. **Provider adapters are unexercised against live endpoints.** The Gemini/OpenAI/Anthropic/loopback clients are covered by offline contract tests and a no-model dry run; no paid or live provider call occurred, so latency, retry, and error-shape behavior are unmeasured. The model seats added on 2026-12-13 are covered by tests with a fake client only.
8. **Local REST security scope — loopback/trusted-preview only.** Both HTTP services are unauthenticated and reject credential headers; they are not hardened for public internet exposure.
9. **In-container divergence is compared during a run — closed 2026-12-10, Docker path unexecuted here.** `run_task.py` installs a guard into the temporary evaluator (`patch_divergence_guard`, implemented in `studio_trusted/divergence.py`). For the seed and for every evolved candidate the guard recomputes the controller score from the candidate source and compares it with the `scores_to_maximize` the evaluator returns. In `enforce` mode a candidate whose claim exceeds the controller score, or whose score the controller cannot confirm, is rejected with the evaluator's own execution error, so upstream's step loop logs it and never registers the program; a divergent seed aborts the run. Every comparison is appended to `runs/latest_divergence.jsonl`, and a run that rejected a candidate exits with status 3. Limits: the recomputation is capped at the isolation ceiling of 300 s and runs with the standard library only. No Docker daemon exists in this workspace, so the guard was exercised with the upstream evaluator's container call replaced by the namespaces sandbox; the upstream-compat workflow runs the same test against a real checkout every week.

## Rerunnable reviewer checklist

```bash
python3 -m pip install -r requirements-studio.txt
# pytest runs the unittest-style classes unchanged; unittest discover also works.
python3 -m pip install -r requirements-dev.txt
python3 -m pytest tests -q                    # full suite
python3 -m pytest tests -q -m "not slow"      # fast loop, no sandbox/Java
python3 -m pytest tests -q -m isolation       # the boundary proofs only
python3 -m unittest discover -s tests         # equivalent, no pytest needed

python3 studio.py validate
python3 -m ruff check .
python3 -m ruff format --check .
python3 -m mypy
python3 evaluation_readiness.py --json
python3 -m unittest discover -s tests -v

# Isolated end-to-end solve + council + ledger:
export STUDIO_LEDGER_DB="$(mktemp -d)/ledger.sqlite3"
python3 studio.py solve tasks/interval_scheduling_qaoa --record --json
python3 studio.py council tasks/interval_scheduling_qaoa --intent local_solve --solve --record
python3 studio.py council tasks/interval_scheduling_qaoa --intent candidate_execution --json
python3 studio.py ledger rankings --task interval_scheduling_qaoa
python3 studio.py ledger health

# Live REST + docs + Newman + Redocly (see postman/README.md):
./run_local_studio.sh
# Prompt pack in every wire form, then ingest each transcript shape:
python3 studio.py council tasks/interval_scheduling_qaoa --intent local_solve --prompt-pack --emit toon > /tmp/pack.toon
python3 studio.py council tasks/interval_scheduling_qaoa --intent local_solve --prompt-pack --emit xml  > /tmp/pack.xml
python3 studio.py council-ingest /tmp/transcript.toon --format toon --task tasks/interval_scheduling_qaoa

npx --yes newman@6.2.1 run postman/AlphaEvolve-Studio-Local.postman_collection.json \
  --env-var 'baseUrl=http://127.0.0.1:8765' --reporters cli
npx --yes @redocly/cli@2.87.0 lint --extends minimal \
  --skip-rule operation-2xx-response local_studio/web/openapi.yaml

# Optional Spring sidecar (JDK 17+ & Maven 3.9+):
mvn -B -f services/score-service/pom.xml verify
```
