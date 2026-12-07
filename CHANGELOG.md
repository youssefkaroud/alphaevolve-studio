# Changelog

This is a local working changelog. It does not imply a public release or upstream endorsement.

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
