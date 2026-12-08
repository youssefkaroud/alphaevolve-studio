# Changelog

This changelog records project changes; it does not imply upstream endorsement or evaluator-security approval.

## Provenance ledger, five-mindset AI council, OpenAPI UI, and Spring score sidecar — 2026-12-08

- Added `studio_ledger/` (`domain.py`, `schema.sql`, `store.py`): canonical normalizers, recursive credential/size guards, six trust tiers with verified/rankable rules, SQLite WAL storage (`0600`/`0700`, `$STUDIO_LEDGER_DB` or `.studio/ledger.sqlite3`), content-digest idempotency (`replay` vs `409`), `model_score_rankings` view, score summaries, and observed run-health rollups.
- Added `studio_council/`: 15 named principles (12 adapted from MIT-licensed `backnotprop/pstack`, © 2026 Lauren Tan; 3 Studio invariants), a five-criterion rubric, framed task/solve evidence, four independent specialist seats plus adversarial cross-review and Arbiter synthesis, single-model prompt packs, and `validate_transcript` guardrails that recompute `safety` from live readiness and refuse gate/execution/QPU escalation.
- Extended `studio.py` with `solve --record`, `council` (`--intent`, `--solve`, `--prompt-pack`, `--record`), `council-ingest`, and `ledger` subcommands (`stats`, `servers`, `server-upsert`, `runs`, `run-record`, `scores`, `score-record`, `rankings`, `score-summary`, `health`, `councils`).
- Added `studio_api.py` (17 stdin→stdout operations) wired into `LocalStudioServer.java` under `/api/v1/*` (servers, runs, scores, rankings, score summary, health summary, ledger stats, declarative solves, council deliberations/prompt packs/transcript ingest/sessions), with credential-header rejection before routing, query allowlists, `405` + `Allow`, and `503 helper_unavailable` fail-closed behavior.
- Reworked `local_studio/web/openapi.yaml` (OAS 3.0.3, 21 paths; distinct `SolverMethod` vs `SolutionMethod`) and added offline Swagger UI at `/docs` backed by hash-pinned `swagger-ui-dist@5.36.0` assets under strict same-origin CSP. Added live OpenAPI response validation (`tests/test_openapi_contract.py`) and expanded the Postman collection to 20 requests / 68 assertions, rerunnable against one database.
- Added optional `services/score-service/` (Spring Boot 3.3.5, Java 17, JPA, Flyway `V1`, Hibernate `ddl-auto: validate`, H2 PostgreSQL mode + PostgreSQL/Supabase profiles, springdoc `/v3/api-docs`, fail-closed `ScoreBoundaryProperties`, streaming body cap, strict Jackson coercions, safe `{error, code}` handling), JUnit/MockMvc tests, offline `tests/test_score_service_parity.py`, and a `score-service` Maven CI job.
- Updated third-party notices (`backnotprop/pstack` MIT; `swagger-ui-dist` Apache-2.0 + `NOTICE`) and added `docs/ai-council-and-scores.md` and `docs/project-review.md`.
- Verification in the authoring workspace: **128/128 unit/contract tests passed (0 skips)**; `test_openapi_contract` + `test_local_studio_api` **18/18**; `test_score_service_parity` **8/8** (including `JavacTask.parse()` over all 49 sidecar sources and SQLite execution of `V1` checks/FK/view); Redocly minimal lint **valid, 0 warnings/errors**; Newman **20/20 requests and 68/68 assertions passed twice against the same temporary database**; `interval_scheduling_qaoa` returned `01010101` = `23.0` (exact `23.0`, gap `0.0`; analytic expectation `13.9699`). Spring `mvn verify` could not run in the sandbox (Maven Central unreachable) and **passed in GitHub Actions run `48117987427`** (`score-service` job, Temurin 17: **22 JUnit tests, 0 failures/skips**, Flyway `V1` + Hibernate `validate` + MockMvc + springdoc); earlier CI runs caught and fixed the `StreamReadException` import package, record `@AssertTrue`→422 error mapping, final-spec `ApiError` component registration, unknown-length request mock, and header/body mismatch test fixture. No candidate evaluation, Docker run, live PostgreSQL/Supabase run, model-provider call, paid spend, or QPU job occurred, and both execution gates remain `False`.

## Task-configurable genetic and QUBO search — 2026-12-06

- Added a per-task genetic candidate-population adapter with scored tournament parent selection and elitist replacement. It is installed only in a temporary upstream checkout copy; the existing LLM diff step remains the offspring proposer and the configured evaluator remains the scoring path.
- Added task-configurable classical genetic, local statevector QAOA p=1, and hybrid solvers for declarative QUBO problems, exposed through `studio.py solve` without executing task code.
- Added an eight-job interval-scheduling task that configures both integrations and reports an exact small-instance classical reference.
- Candidate execution readiness, hidden-key model runs, per-run paid-call consent, and the classical-simulation/no-QPU boundary remain unchanged.
- Verification: 94 unit tests passed; task/template validation passed 7/7; the local QAOA fixture returned objective 23.0 against the exact classical reference 23.0; Python, shell, JavaScript, whitespace, and Markdown-link checks passed. No gated task-candidate evaluation or Docker run occurred; no model-provider API call or paid spend occurred, and no QPU job was submitted.

## Independent project formalization and genetic/quantum research harness — 2026-12-06

- Defined AlphaEvolve Studio as an independent project and its repository as its official public home, while preserving the explicit Google DeepMind non-affiliation disclaimer. Recorded that rights/provenance approval for the selected standalone publication was confirmed by the project owner.
- Added governance, contribution, security, support, conduct, code-owner, issue-reporting, and pull-request guidance.
- Added least-privilege GitHub Actions checks for unit tests, task validation, syntax, loopback REST smoke tests, and OpenAPI lint. The workflow has read-only repository permissions and no provider credentials.
- Improved genetic-demo accounting so generation/evaluation counts cover only scored populations. Added an opt-in plateau-restart heuristic and a paired-seed, equal-evaluation-budget comparison; its small XOR smoke result is mixed, not evidence of a general improvement.
- Added bounded exact classical Max-Cut enumeration and a local p=1 QAOA angle-grid sweep, making the classical baseline and optimality gap visible. The simulator remains classical; no QPU/provider integration was added.
- Made the documented shell entry points executable. Verification passed: 77 unit tests, `studio.py validate` 6/6, Newman 8 requests/21 assertions/0 failures, YAML/syntax checks, and Redocly OpenAPI lint. No Docker candidate evaluation, model/API call, paid spend, QPU job, or provider call was performed.

## Local web/API and request-efficiency workbench — 2026-12-06

- Added a JDK-only Java HTTP server, same-origin browser UI, REST contract, and JDK-only Java client within the standalone AlphaEvolve Studio (not the Jakarta/SOA demo).
- Added local task scaffolding, static validation, catalogue/readiness APIs, and a generic evaluation submission surface that visibly fails closed with HTTP 423. Candidate execution remains blocked in both the local REST surface and supported terminal runner until trusted scoring and adversarial isolation checks pass.
- Preserved hidden `GEMINI_API_KEY` input and paid-call consent in the terminal wrapper; the web/server/client launchers strip provider credential variables and expose no key field or run endpoint.
- Added request-size preview with a rough UTF-8-bytes/4 estimate, exact-duplicate-only context compaction, unchanged protected fields, and an original-request fallback. Optional runner integration applies selected context only to the temporary upstream prompt; original files remain untouched.
- Verification: 72 local tests passed; Studio validation passed 6/6; Python, shell, JDK server/client, and JavaScript syntax checks passed. A no-model upstream dry-run with context compaction succeeded.
- Added a Postman v2.1 collection for the REST API and Newman instructions; the run passed **8 requests and 21 assertions with 0 failures**. Redocly OpenAPI validation passed for the served Swagger contract.
- No Docker evaluation, model/API call, API spend, public release, upstream submission, commit, or push was performed.

## Studio workbench improvements — 2026-12-06

- Added an offline-first terminal dashboard, catalog, doctor, schema/preflight validation, test command, and safe run-log reporting.
- Routed terminal runs through the existing `run_secure.sh` consent gate; live calls still require `--allow-paid-model-calls` and this is not a spending cap.
- Made task scaffolding discover templates dynamically, support dry-run planning, stage writes, refuse existing destinations, and update generated task names.
- Added a deterministic weighted-interval-scheduling template and tests for feasibility, half-open intervals, and score reproducibility.
- Added no-model regression coverage for the terminal and scaffolder.
- No Docker integration/evaluation, model/API call, upstream submission, public release, commit, or push was performed.

## Quantum/genetic research package — 2026-12-06

- Added a cited architecture brief distinguishing the official AlphaEvolve source repository, hosted product availability, deep neuroevolution research, and task-specific real quantum-classical integration.
- Added an internal-preview readiness package with explicit rights, evaluator-integrity, release-validation, no-spend, and no-endorsement gates. Preview readiness remains HOLD.
- Added a standard-library-only local prototype: a two-hidden-layer genetic network for XOR, a provider-neutral QAOA interface, and a tiny classical statevector simulator. No provider API or QPU job was used.
- Expanded offline coverage to 45 passing tests; `studio.py validate` remains 6/6. Docker remains unavailable and evaluator integrity remains unresolved.
