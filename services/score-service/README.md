# AlphaEvolve Studio Score Service (optional Spring Boot sidecar)

A provenance-bound observation store for Studio **server instances**, **service runs**, **model/solver scores**, **run-health rollups**, and **advisory council session archives**.

It is a sibling to the stdlib-Python SQLite ledger (`studio_ledger/`, exposed through `studio.py` and the local workbench `/api/v1/*` routes): both implement the same domain contract (`studio_ledger/domain.py`), trust-tier isolation, identifier rules, and idempotency semantics, backed here by **Spring Boot 3.3 (Java 17) + Spring Data JPA + Flyway** on **H2 (PostgreSQL mode)** or **PostgreSQL / Supabase**.

> **What this service never does:** it never executes candidate code, never calls a model provider, never runs a solver or scorer itself, and never touches quantum hardware. Recording a score is an attestation bound to `configSha256` (plus `candidateSha256` / `scorerSha256` where applicable), not an independent verification unless the trust tier says so.

## Quickstart

Requires **JDK 17+** and **Maven 3.9+**.

```bash
# File-backed H2 in PostgreSQL compatibility mode, loopback 127.0.0.1:8081:
./services/score-service/run_score_service.sh

# Ephemeral in-memory H2:
./services/score-service/run_score_service.sh --h2mem

# Run tests (Flyway V1 migration + Hibernate ddl-auto=validate + MockMvc):
mvn -B -f services/score-service/pom.xml verify
```

Once running:

- OpenAPI JSON: `http://127.0.0.1:8081/v3/api-docs`
- Swagger UI: `http://127.0.0.1:8081/swagger-ui.html`
- Live health/readiness: `http://127.0.0.1:8081/api/v1/health`
- Ledger policy & counts: `http://127.0.0.1:8081/api/v1/ledger`

Copy `.env.example` only as a variable-name reference — it contains placeholders, never real credentials. Default file-backed H2 needs no environment variables; `SCORE_H2_PATH` defaults to `./data/studio-scores` (git-ignored).

## HTTP API (`/api/v1`)

All errors return `{"error": "<safe message>", "code": "<machine_code>"}` without echoing rejected secret values, SQL, or stack traces.

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/api/v1/health` | Live `SELECT 1` DB check, Flyway/validate marker, fail-closed boundary flags, counts |
| `GET` | `/api/v1/health/summary?serverKey=` | Observed run rollup: status counts, error events/rate, work-verified runs, min/mean/max ms, budget counts, per-kind breakdown |
| `GET` | `/api/v1/ledger` | Counts, trust-tier policy table, seat IDs, boundary mode |
| `GET` / `POST` | `/api/v1/servers` | List / upsert server instances (201 created, 200 updated) |
| `GET` / `PUT` | `/api/v1/servers/{serverKey}` | Fetch (with recent runs + health) / path-keyed idempotent upsert |
| `GET` / `POST` | `/api/v1/runs` | List (filter `serverKey`, `runKind`, `taskName`, `status`, `limit`) / idempotent run record |
| `GET` | `/api/v1/runs/{runId}` | Fetch one run observation |
| `GET` / `POST` | `/api/v1/scores` | List (filter `taskName`, `metricName`, `trustTier`, `subjectId`, `limit`) / idempotent score record |
| `GET` | `/api/v1/scores/{scoreId}` | Fetch one score observation |
| `GET` | `/api/v1/scores/rankings?taskName=…&metricName=objective` | Rank within `(taskName, metricName, trustTier)`; non-rankable tiers reported in `excludedNonRankable` |
| `GET` | `/api/v1/scores/summary?taskName=` | Counts by trust tier and subject kind |
| `GET` / `POST` | `/api/v1/council/sessions` | List metadata / archive an advisory council session (transcript returned on create & get-by-id only) |
| `GET` | `/api/v1/council/sessions/{sessionId}` | Fetch one archived advisory session including its transcript |

Query parameters are allowlisted per route, must appear once, and are capped at 200 characters; `limit` is `1..200` (default `50`). Unknown query parameters return `400 invalid_request`.

### Idempotency

`POST /runs`, `POST /scores`, and `POST /council/sessions` accept `idempotencyKey` in the JSON body and/or the `Idempotency-Key` header:

- Both present → they must match (`400` otherwise).
- First write → `201 Created`, `idempotentReplay: false`.
- Same key + identical normalized content → `200 OK`, `idempotentReplay: true`, original `id`. Normalized defaults (`runCount=1`, `sampleCount=1`, `withinBudget`, `optimalityGap`, sorted `vetoedBy`) are part of the canonical `recordDigest`, and concurrent first writes are settled against `UNIQUE(idempotency_key)`.
- Same key + different content → `409 Conflict` (`idempotency_conflict`). Reused keys are never overwritten.

### Example session

```bash
BASE=http://127.0.0.1:8081
CFG=$(printf 'interval-qaoa-demo-config' | sha256sum | cut -d' ' -f1)

curl -sS -X PUT "$BASE/api/v1/servers/sidecar-local" \
  -H 'Content-Type: application/json' \
  -d '{"kind":"spring_score_service","displayName":"Local sidecar","baseUrl":"http://127.0.0.1:8081","status":"online"}'

curl -sS -X POST "$BASE/api/v1/runs" \
  -H 'Content-Type: application/json' \
  -H 'Idempotency-Key: demo:run:0001' \
  -d '{"runKind":"solve","serverKey":"sidecar-local","taskName":"interval_scheduling_qaoa","status":"ok","durationMs":42,"latencyBudgetMs":500,"workVerified":true,"limiter":"single observed run; not a benchmark"}'

curl -sS -X POST "$BASE/api/v1/scores" \
  -H 'Content-Type: application/json' \
  -H "Idempotency-Key: demo:score:exact:0001" \
  -d "{\"subjectKind\":\"baseline\",\"subjectId\":\"exact-dp\",\"taskName\":\"interval_scheduling_qaoa\",\"metricName\":\"objective\",\"metricValue\":23.0,\"direction\":\"maximize\",\"trustTier\":\"exact_classical\",\"backend\":\"exact-dp\",\"configSha256\":\"$CFG\",\"evidence\":\"Exhaustive reference on the bounded 8-job instance.\"}"

curl -sS "$BASE/api/v1/scores/rankings?taskName=interval_scheduling_qaoa"
curl -sS "$BASE/api/v1/health/summary?serverKey=sidecar-local"
```

`GET /api/v1/runs/{id}` and `GET /api/v1/scores/{id}` require canonical lowercase UUIDs; identifiers and digests follow the same regexes as `studio_ledger/domain.py` (parity-tested).

## Trust tiers and the fail-closed boundary

Rankings never mix trust tiers:

| `trustTier` | Verified | Rankable | Notes |
| --- | --- | --- | --- |
| `exact_classical` | yes | yes | Exhaustive/exact classical reference on the declared bounded instance |
| `trusted_rescore` | yes | yes | Requires `scorerSha256`; **refused** unless the external trusted boundary is approved |
| `local_simulator` | no | yes (diagnostic) | Classical CPU simulation (e.g. `p=1` statevector QAOA); not QPU evidence |
| `classical_heuristic` | no | yes (diagnostic) | Classical heuristic search on a declared instance |
| `advisory_council` | no | **no** | Advisory assessment only; listed in `excludedNonRankable` |
| `untrusted_candidate_claim` | no | **no** | Candidate-claimed output retained for audit; listed in `excludedNonRankable` |

Additional invariants mirror `studio_ledger.domain`:

- `subjectKind="candidate"` requires `candidateSha256`.
- `quantumHardwareUsed=true` is always rejected (`422`) — Studio has no QPU execution path.
- An `ok` run requires `workVerified=true` and `errorCount=0`; an `error` run requires `errorCode`.
- `candidateCodeExecuted=true` requires `executionAllowed=true` (and `workVerified=true` on runs) and a tier that permits candidate execution.
- **Default `local` boundary** (`SCORE_BOUNDARY=local`) refuses `executionAllowed=true`, executed candidate code, any provider calls, `readinessExecutionAllowed=true`, and `trusted_rescore` (`422 domain_invariant_violation`).
- **`trusted` boundary** (`SCORE_BOUNDARY=trusted`) is still fail-closed: `effectiveExecutionAllowed` is true only when **both** `SCORE_TRUSTED_SCORER_READY=true` and `SCORE_ISOLATION_INTEGRATION_PASSED=true`. Self-registration of a server cannot open its own execution gate.

Council session records are archives, not promotions: storing a session never changes score trust tiers, readiness gates, or `evaluation_readiness.py`. (The Python workbench additionally validates live transcript structure through `studio_council`; this sidecar checks envelope invariants, veto/verdict consistency, readiness mirroring, credential guards, and transcript size.)

## Persistence: H2 and PostgreSQL / Supabase

`src/main/resources/db/migration/V1__studio_score_ledger.sql` is the single migration for both engines:

- Bounded `VARCHAR(n)` lengths match every JPA `@Column(length=n)`, `BOOLEAN`, `DOUBLE PRECISION`, `BIGINT`/`INTEGER`, and `TIMESTAMP(6) WITH TIME ZONE`, so `spring.jpa.hibernate.ddl-auto=validate` verifies entity↔migration alignment on startup (no Hibernate DDL generation).
- Check constraints back up service validation for enum sets, QPU=`FALSE`, score bounds, `trusted_rescore` scorer hashes, and executed-candidate tier rules; foreign keys use `ON DELETE SET NULL`.
- `model_score_rankings` is a SQL window view partitioned by `(task_name, metric_name, trust_tier)` over rankable tiers only; `GET /scores/rankings` exposes the same policy with explicit `excludedNonRankable` counts.

For **PostgreSQL / Supabase**, export credentials from your secret store into the process environment (never YAML or `.env.example`):

```bash
export SPRING_DATASOURCE_URL='jdbc:postgresql://<pooler-host>:6543/postgres?sslmode=require&prepareThreshold=0'
export SPRING_DATASOURCE_USERNAME='<db-user>'
export SPRING_DATASOURCE_PASSWORD='<db-password>'
# Run Flyway on the direct (5432) or session-pooler endpoint so advisory locks + DDL share a session:
export SCORE_FLYWAY_URL='jdbc:postgresql://<direct-host>:5432/postgres?sslmode=require'
export SCORE_DB_POOL_SIZE=5
./services/score-service/run_score_service.sh --postgres
```

Verified on 2026-12-12 against a disposable Supabase project (PostgreSQL 17.12,
free tier, deleted the same day; no project reference or credential is in this
repository): `V1` applies as written, and SQL checks confirmed the column types
and lengths, 16 indexes, 25 check constraints, the three `ON DELETE SET NULL`
foreign keys, the error codes for invalid enum values (`23514`), duplicate keys
(`23505`), unknown foreign keys (`23503`) and over-long strings (`22001`), and
the order of `model_score_rankings`. The Spring Boot `postgres` profile has not
been booted against PostgreSQL, so the Flyway run, Hibernate `validate` and
pooler behaviour are still unverified.

## Security & measurement boundaries

- Binds `127.0.0.1:8081` by default; the API is unauthenticated by design and must not be exposed to untrusted networks without an authenticating gateway.
- `Authorization`, `Proxy-Authorization`, `X-Api-Key`, and `X-Goog-Api-Key` headers are rejected (`400 credential_rejected`) before routing — the service holds its own DB configuration.
- Deserialized DTOs (including nested maps/lists) are recursively scanned for secret/command field names (camelCase and snake_case) and common token/private-key/credentialed-URI patterns; nothing rejected is echoed back.
- Request bodies are capped both by `Content-Length` and a counting servlet stream (`studio.scores.max-body-bytes`, default 1,500,000 B), plus Jackson parser depth/number/name/string/document limits and the 240,000 B transcript cap (`413 payload_too_large`).
- Strict JSON: unknown fields, trailing tokens, non-finite numbers, string-to-scalar coercions (`"workVerified":"true"`), and float-to-integer coercions (`"durationMs":12.5`) are rejected.
- API responses carry `nosniff`, `Cache-Control: no-store`, `Referrer-Policy: no-referrer`, `X-Frame-Options: DENY`, and `default-src 'none'; frame-ancestors 'none'`.
- **Measurement honesty (pstack-inspired):** every run/score carries count (`runCount`/`sampleCount`), spread when measured, limiter, and `workVerified`. Health rollups report observed wall-clock `min`/`mean`/`max` over recorded runs — not load-test percentiles — and a single run is never presented as a benchmark. Unverified checks remain explicit gaps.

## Tests

- **Offline parity (`tests/test_score_service_parity.py`, runs in the root Python suite without Maven):** Java enums + `TrustTier` flags/descriptions vs `studio_ledger.domain`; identifier regexes and limits; `V1` vs `studio_ledger/schema.sql` tables, nullability, defaults, FKs, enum checks, indexes, and ranking view; execution of `V1` CHECK/FK/view logic; JPA `@Column(length)` ↔ `VARCHAR(n)`; DTO component sets; fail-closed/secret-free config; and `JavacTask.parse()` syntax checking of all Java sources (with a negative self-test).
- **`mvn verify` (`.github/workflows/offline-checks.yml` → `score-service` job):** boots the real app on `h2mem` so Flyway `V1` + Hibernate `validate` must both succeed, then exercises MockMvc integration flows (`ScoreServiceApiTest`, `TrustedBoundaryGateTest`, `ApprovedTrustedBoundaryTest`) and unit tests (`PayloadGuardTest`, `RequestBoundaryFilterTest`). Surefire is configured with `failIfNoTests=true` and `failIfNoSpecifiedTests=true`.
