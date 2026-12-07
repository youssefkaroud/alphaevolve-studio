# Changelog

This changelog records project changes; it does not imply upstream endorsement or evaluator-security approval.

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
