# Postman and Swagger/OpenAPI REST API checks

This folder contains a Postman v2.1 collection for the local Studio REST API (`AlphaEvolve-Studio-Local.postman_collection.json`, **21 requests, 52 test blocks and 108 assertions**). Every request uses synthetic or deterministic offline fixtures, makes no model-provider call, executes no candidate code, touches no QPU, and creates no task files.

## What the collection exercises

| Area | Checks |
| --- | --- |
| Response boundary (all requests) | `X-Content-Type-Options: nosniff` (collection-level test) |
| Readiness & health | `GET /api/v1/readiness` mirrors `evaluation_readiness.py` (the gate state of the host it runs on); `GET /api/v1/health/summary` rolls up recorded runs |
| Static validation & preview | `POST /validate` on `interval_scheduling_qaoa`; `POST /request-preview` keeps execution terminal-only |
| Credential & gate refusal | Credential fields are rejected (`400`); `/evaluations` stays `423`; `executionAllowed=true` run claims are refused (`422`) |
| Servers & idempotency | `PUT /api/v1/servers/{serverKey}` upsert; `POST /api/v1/runs` replay returns the same run with `idempotentReplay: true`; changed content under the same key returns `409` |
| Real local solve | `POST /api/v1/solves` runs the deterministic QAOA solver (`01010101` = `23.0`, exact gap `0.0`) and records 1 run + 3 provenance-bound score rows |
| Trust-tier rankings | `GET /api/v1/scores/rankings` keeps `exact_classical` and `local_simulator` in separate groups and lists `untrusted_candidate_claim` under `excludedNonRankable` |
| Advisory AI council | `POST /api/v1/council/deliberations` offline 5-seat review; `candidate_execution` intent is forced closed (`blocked` + `critic` veto); gate-escalated transcript ingest returns `422`; prompt pack generation stays advisory |
| Served API docs | `/docs` serves the vendored Swagger UI page under strict CSP, its same-origin JS initializer, and `/openapi.yaml` with the core route declarations |

The collection is **safe to re-run against the same ledger database**: workflow steps that assert replay use fixed keys (`postman:health:0001`, `postman:claim:0001`) and collection variables (`runId`, `escalatedTranscript`) chained across requests. A fresh run creates new rows only for keys that intentionally vary per run.

## Run with Newman (Postman's collection runner)

Start Studio on loopback with an isolated ledger path (the same pattern CI uses, so `.studio/` stays untouched), then run Newman from the repository root:

```bash
export STUDIO_LEDGER_DB="$(mktemp -d)/ledger.sqlite3"
./run_local_studio.sh
```

In a second shell:

```bash
npx --yes newman@6.2.1 run postman/AlphaEvolve-Studio-Local.postman_collection.json \
  --env-var 'baseUrl=http://127.0.0.1:8765' \
  --reporters cli
```

If the server is already running, omit `STUDIO_LEDGER_DB` for the Newman step — only the server process opens the database. Re-running Newman against that same server still passes.

The collection's built-in `baseUrl` is `http://127.0.0.1:8765`. Override it only when testing a trusted server you are authorized to reach. Postman Desktop runs on your own machine, so `127.0.0.1` refers to that machine; set `baseUrl` to the reachable trusted preview origin if the server is remote. This service is unauthenticated, refuses credential headers, and must not be exposed to a public or untrusted network. No API key belongs in the collection or environment.

## Validate and browse the Swagger/OpenAPI contract

The contract is `local_studio/web/openapi.yaml` (OAS 3.0.3) and is also served at `/openapi.yaml`. While the server is running, open **`http://127.0.0.1:8765/docs`** for interactive Swagger UI backed by vendored `swagger-ui-dist@5.36.0` assets (no CDN calls; provenance hashes live in `local_studio/web/swagger/vendor/PROVENANCE.json`).

Lint the contract statically with Redocly:

```bash
npx --yes @redocly/cli@2.87.0 lint --extends minimal \
  --skip-rule operation-2xx-response \
  local_studio/web/openapi.yaml
```

The one skipped style rule is intentional: `/evaluations` has no success response by design — it returns HTTP 423 while the execution gate is closed, and remains terminal-only if it later passes.

Three complementary layers keep spec and runtime aligned:

1. **Redocly** statically lints `local_studio/web/openapi.yaml`.
2. **`tests/test_openapi_contract.py`** checks static parity (enums, DTO fields, vendored asset hashes) and validates **live JSON responses** from `LocalStudioServer` against their declared OpenAPI schemas.
3. **Newman** exercises the end-to-end multi-step REST workflow through `./run_local_studio.sh`, including idempotent replay and conflict paths.
