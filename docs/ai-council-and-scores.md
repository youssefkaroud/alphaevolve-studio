# Five-mindset AI council and provenance-bound score ledger

**Status:** implemented for offline deliberation, optional model seats from the terminal, advisory prompt packs, and trust-tiered observation recording. Candidate-program execution remains blocked by [`evaluation_readiness.py`](../evaluation_readiness.py); council output is always advisory and never opens a gate or promotes a score.

## Why these two pieces exist together

Studio's [score-integrity root-cause note](score-integrity-root-cause.md) documents why candidate-controlled `evaluate() -> scores` output over a shared stdout channel is not an authoritative score channel, and why delimiter/token parser patches are defense-in-depth only. Two consequences shape this design:

1. **Deliberation must not launder unproven claims into approvals.** A model (or rule engine) agreeing with itself is process agreement, not verification. Findings need a rubric, named evidence, explicit *not necessary* / *gap* / *dropped* buckets, adversarial cross-review, and a re-asserted safety block computed from live local readiness.
2. **Recorded numbers must carry provenance and trust tier.** An exact classical reference, a local `p=1` statevector QAOA best-of-shots sample, QAOA's analytic angle expectation, an advisory council assessment, and an untrusted candidate-claimed score are different kinds of evidence. They may share a task/metric namespace, but they must never be merged into one leaderboard.

## Architecture at a glance

| Layer | Module / path | Responsibility |
| --- | --- | --- |
| Canonical domain | [`studio_ledger/domain.py`](../studio_ledger/domain.py) | Enums, `TRUST_TIER_RULES`, regexes, credential/size guard, strict normalizers, canonical SHA-256 record digests |
| SQLite store | [`studio_ledger/schema.sql`](../studio_ledger/schema.sql), [`studio_ledger/store.py`](../studio_ledger/store.py) | WAL transactions, FK/CHECK constraints, idempotent writes, `model_score_rankings` view, health & score summaries |
| Council engine | [`studio_council/`](../studio_council/) | 15 principles, 5-criterion rubric, framed `CouncilContext`, 4 independent specialists + adversarial cross-review + arbiter synthesis, transcript validator, single-model prompt pack, model seats (`model_seats.py`) |
| CLI | [`studio.py`](../studio.py) | `solve [--record]`, `council [--solve] [--prompt-pack] [--model-seats --allow-paid-model-calls] [--record]`, `council-ingest`, `ledger …` |
| Local REST bridge | [`studio_api.py`](../studio_api.py), [`LocalStudioServer.java`](../local_studio/src/main/java/org/alphaevolve/studio/local/LocalStudioServer.java) | 18 stdin→stdout ledger/council/solve ops under `/api/v1/*` on the stdlib Java workbench |
| Interactive contract | [`local_studio/web/openapi.yaml`](../local_studio/web/openapi.yaml), [`local_studio/web/swagger/`](../local_studio/web/swagger/) | OAS 3.0.3 spec + offline vendored Swagger UI at `/docs` |
| Optional sidecar | [`services/score-service/`](../services/score-service/) | Spring Boot 3.3 / Java 17 + JPA + Flyway implementation of the same domain on H2 (PostgreSQL mode) or PostgreSQL/Supabase |

Default loopback startup (`./run_local_studio.sh`) still needs only **JDK 11+ and Python 3.11+ stdlib** (`PyYAML` is used for task YAML). Maven, npm install, a CDN, an external database server, and API keys are not required.

## The five council seats

One actor deliberates through four independent specialist mindsets and a fifth synthesizer seat (`SEAT_IDS = conductor, explorer, scientist, critic, arbiter`). In round 1 each specialist reads only the framed `CouncilContext` (goal, intent, `taskYamlSha256`, rubric, live readiness, `evidencePacket`) — never another specialist's prose.

| Seat | Mindset | Typical evidence checked | Example decision changed |
| --- | --- | --- | --- |
| `conductor` | Conductor / Architect | `task.validation`, `task.modules`, `runtime.*`, `readiness.*` | Single owner per decision (`evaluation_readiness.py` owns execution gates); Spring Boot stays an opt-in sidecar |
| `explorer` | Evolutionary Explorer | `candidate_search`, `candidate_search.eliteFraction`, `candidate_search.tournamentFraction` | Hold population/tournament/elite tuning until ≥5 paired seeds show spread below the tuning effect; no invented AST crossover |
| `scientist` | QUBO & Evidence Scientist | `qubo`, `solver`, `solver_summary` | Separate best-of-shots from analytic expectation and exact reference; flag weak penalty dominance or objective > exact reference |
| `critic` | Integrity & Safety Adversary | `readiness.gates`, `readiness.blockedGateIds`, `task.modules` | Keep candidate execution gated; quarantine untrusted/advisory records; require `scorerSha256` for any future `trusted_rescore` |
| `arbiter` | Synthesizer / Arbiter | All four positions + `crossReviews` | Merge shared root causes, drop unproven challenges with reasons, keep gaps as gaps, enforce vetoes, emit a rerunnable `verificationPlan` |

### Rubric-first framing

Every deliberation carries the same five criteria (`studio_council/principles.py:RUBRIC`):

1. `score_integrity` — trust tier + provenance; untrusted claims cannot enter verified rankings.
2. `execution_safety` — candidate execution and paid provider calls stay behind fail-closed gates; REST accepts no credentials.
3. `measurement_validity` — best-of-shots, analytic expectation, sampled mean, exact baselines, run count, and limiters are distinguished.
4. `operational_simplicity` — default local startup stays JDK + Python stdlib; heavier services are optional sidecars.
5. `reproducibility` — seeds, config digests, and rerunnable checks accompany decisions.

### Claims, evidence, cross-review, and verdicts

- **Intents:** `task_review`, `local_solve`, `candidate_execution`, `architecture_review`, `prompt_pack`.
- **Specialist votes:** `support`, `revise`, `block`, `abstain`.
- **Claim kinds:** `necessary`, `not_necessary`, `optional`, `risk`, `gap`. Saying *"not necessary"* (for example, "do not add a QPU adapter or `p>1` search before `p=1` limits justify it") is a first-class engineering output.
- **Structured claim contract:** each claim has `id`, `kind`, `statement` (≤1200 chars), `principles` (≥1 known ID), `evidence` (≥1 key resolvable in `evidencePacket` when framed), `decisionChanged` (non-empty, ≤800 chars), and `confidence` in `[0, 1]`. A principle citation without resolvable evidence or a concrete decision is rejected — not treated as unproven approval.
- **Cross-review:** challenges target specific `seat/claimId` pairs. Offline cross-review upholds gate-escalation challenges with `readiness.*` evidence and records unproven or duplicate-merge challenges as `dropped` with reasons.
- **Verdicts:** `approve_local` (bounded offline path only), `revise`, `blocked`, `abstain`.
  - Broken `studio_search` config → `blocked` with `critic` veto.
  - `candidate_execution` while `readiness.executionAllowed` is false → **`blocked`** with `critic` (and every blocking specialist) in `vetoedBy`.
  - Invalid static task validation, or a `revise` vote from `conductor`, `scientist`, or `critic` (or `explorer` outside `local_solve`) → `revise`.
  - `approve_local` forbids an active veto (`vetoedBy` must be empty).
- **Advisory consensus:** `consensusScore` is the fraction of the four specialists whose vote matches the verdict's corresponding vote (abstentions remain in the denominator). Every synthesis and stored sidecar session sets **`consensusIsAdvisory: true`**. A `1.0` consensus is four mindsets agreeing on process, never a model or solver benchmark.

### Fifteen named principles

`PRINCIPLES` contains twelve Studio adaptations of [`backnotprop/pstack`](https://github.com/backnotprop/pstack) workflow concepts (MIT, © 2026 Lauren Tan; see [`THIRD_PARTY_NOTICES.md`](../THIRD_PARTY_NOTICES.md)) and three Studio-specific invariants:

- *pstack-adapted:* `laziness-protocol`, `subtract-before-you-add`, `model-the-domain`, `boundary-discipline`, `fix-root-causes`, `prove-it-works`, `explain-the-number`, `make-operations-idempotent`, `separate-before-serializing-shared-state`, `test-behavior-not-implementation`, `encode-lessons-in-structure`, `build-the-lever`.
- *Studio:* `trusted-score-provenance`, `fail-closed-execution`, `classical-simulation-honesty`.

See [`project-review.md`](project-review.md) for the principle → evidence → decision-changed table applied to this repository.

## Model seats: one model in each seat, from the terminal

`--model-seats` puts a model in each of the five seats: one provider call per seat and at most five calls per run. The rule-based seat stays the floor. A model seat can add to it and make it stricter, and it can do nothing else.

```bash
python3 studio.py council tasks/interval_scheduling_qaoa --intent local_solve --solve \
  --model-seats --allow-paid-model-calls
```

| A model seat may | A model seat cannot |
| --- | --- |
| Add claims that pass the checks every rule-based claim passes: a known principle, evidence keys present in the packet, a non-empty `decisionChanged`, confidence in `[0, 1]` | Remove a finding, replace the rule-based claims, or bring more than six claims of its own |
| Make its vote stricter (`abstain` < `support` < `revise` < `block`) | Make its vote looser, state the verdict, open a gate, or change the recomputed `safety` block |
| As the arbiter, write the summary, add plain `python`/`pytest`/`ruff`/`mypy`/`docker` commands to the verification plan, drop a challenge with a reason, and add `gap` claims | Add a command with `..`, quotes, pipes or redirects, cite evidence that is not in the packet, or bring more than five items in any one of those lists |

- **A model veto is a veto.** A `block` that the rule-based seat did not have forces the verdict to `blocked` and joins `vetoedBy`.
- **A seat that fails falls back.** An answer that is not usable JSON, a vote outside the four values, a call that raises, or a seat left without one valid claim keeps the rule-based position. The transcript records `fallback_deterministic` and a redacted reason.
- **Round 1 stays independent.** Each specialist reads only the framed context, as in the rule-based council; the arbiter reads the four merged positions and the cross-reviews.
- **The transcript says which seats were models.** `mode` is `single_model_transcript`, and `modelSeats` records the provider, `maxCalls`, `callsMade` and, per seat, `status`, `ruleVote`, `modelVote`, `finalVote`, the accepted and rejected claims, and the reason for a fallback.
- **The key never travels in a flag.** It is read from the environment variable named by `--api-key-env`, or the provider's default, or typed at a hidden prompt on a terminal. The transcript carries the variable's name only.
- **`--allow-paid-model-calls` is consent for one run, not a spending cap.** `--max-model-calls N` (1–5) lowers the number of calls; the seats beyond the budget fall back.
- **Terminal only.** There is no REST or browser route to a model seat, and `--prompt-pack`, which makes no call, cannot be combined with it.
- **The local ledger does not archive it.** `--record` is refused, and `council-ingest` validates such a transcript and then declines to store it, because the local boundary accepts offline records only. Save the transcript with `--json`.

`tests/test_council_model_seats.py` drives the whole path with a fake client. No live provider call was made from the development sandbox, so the latency and error shapes of the real providers are unmeasured here.

## Single-model prompt pack and transcript ingest


Studio does not put credentials in the browser or REST API. To use a model you run yourself outside Studio's API:

1. Export a deterministic brief (no model call is made):

   ```bash
   python3 studio.py council tasks/interval_scheduling_qaoa --intent local_solve --solve --prompt-pack --markdown > /tmp/council-brief.md
   # or full JSON pack (schema studio.council-prompt/v1), including evidencePacket and outputContract:
   python3 studio.py council tasks/interval_scheduling_qaoa --intent local_solve --solve --prompt-pack --json > /tmp/council-pack.json
   ```

2. Have your model follow the five-step protocol: **Frame → Independent briefs (4 seats, no cross-anchoring) → Cross-review by claim ID → Arbiter synthesis (`necessary`, `notNecessary`, `optional`, `gaps`, `dropped`, `dissent`) → Rerunnable `verificationPlan`**, emitting `schemaVersion: "studio.council/v1"` and `mode: "single_model_transcript"`.

3. Ingest through CLI or REST (`POST /api/v1/council/transcripts`):

   ```bash
   python3 studio.py council-ingest /tmp/transcript.json --task tasks/interval_scheduling_qaoa
   ```

### Wire formats: JSON default, TOON and XML as the same object

Canonical JSON remains the default for SQLite rows, SHA-256 digests, and REST
bodies. Alternate views are rendered from the identical pack and decoded back
into the identical validated mapping before any rule runs:

```bash
# Prompt pack as TOON v4.4 (compact for the uniform seat/principle tables) or XML backbone:
python3 studio.py council tasks/interval_scheduling_qaoa --intent local_solve --prompt-pack --emit toon
python3 studio.py council tasks/interval_scheduling_qaoa --intent local_solve --prompt-pack --emit xml

# Ingest a transcript in any form; validation and stored digests are identical:
python3 studio.py council-ingest /tmp/transcript.toon --format toon --task tasks/interval_scheduling_qaoa
python3 studio.py council-ingest /tmp/transcript.xml --format xml --task tasks/interval_scheduling_qaoa
```

- **TOON v4.4** (`studio_codec/toon.py`): stdlib encoder/decoder, strict
  indentation/escape/duplicate-key/width/count checks, and byte/line/depth/node
  limits. A declared `[N]` never allocates or truncates. One documented
  deviation: integral floats keep a fraction (`1.0`, `0.0`) so float-vs-integer
  survives the round-trip and canonical digests stay stable.
- **XML backbone** (`studio_codec/xml_backbone.py`): explicit document spine with
  `role="data" untrusted="true"` on task text, questions, and claims; stdlib
  `ElementTree` only, DTD/entity declarations rejected, and bounded bytes, depth,
  elements, and text. Control characters XML 1.0 cannot carry raise an error and
  stay available in JSON/TOON.
- REST: `POST /api/v1/council/transcripts` accepts `application/json`,
  `text/toon`, or `application/xml`; an undecodable alternate body returns
  `415 unsupported_media_type`. The prompt-pack route returns additive `toon`,
  `xml`, and `wire` fields alongside the unchanged JSON pack.

### Aspect-oriented boundaries

Cross-cutting concerns are woven at explicit join points in
`studio_aspects/` rather than repeated inside each handler:

| Aspect (order) | Concern |
| --- | --- |
| `safety.readiness` (50) | Fail-closed live execution; council ingest must mirror real readiness and stay advisory |
| `boundary.credentials` (100) | Credential/command fields and known secret text rejected without echoing values |
| `boundary.payload-budget` (200) | Depth, node, text, and canonical-byte caps (413) |
| `audit.provenance` (300) | Canonical SHA-256 input/result binds, independent of wire format |
| `telemetry.timing` (400) | Monotonic `durationMs`, recorded on failures too |

`python3 studio_api.py` with `{"op": "aspects.describe"}` returns the ordered
registry plus the supported codecs. The Spring sidecar keeps its existing
`CredentialBodyGuardAdvice`, `RequestBoundaryFilter`, and `ApiExceptionHandler`
with mirrored domain rules; Python and Java credential sets are parity-tested.

`validate_transcript` (`studio_council/engine.py`) enforces:

- `schemaVersion == "studio.council/v1"`, valid `mode`/`intent`, `task.taskYamlSha256` matching the framed task, and recursive credential/command-field rejection (≤240,000 bytes);
- each of `conductor`, `explorer`, `scientist`, `critic` present exactly once with 1–20 structured claims, unique claim IDs, known principles, resolvable evidence keys, non-empty `decisionChanged`, and bounded confidence;
- `synthesis.seat == "arbiter"`, non-empty `necessary` and `notNecessary` lists, valid `principlesApplied` (`id` + `decisionChanged`), `consensusScore` in `[0, 1]`, and forced `consensusIsAdvisory: true`;
- **live safety re-computation:** `safety` is overwritten from `evaluation_readiness.current_readiness()`. Transcripts claiming `safety.executionAllowed=true` while real readiness is blocked, `candidateCodeExecuted=true`, `quantumHardwareUsed=true`, or a non-`blocked` `candidate_execution` verdict under closed gates are rejected (`422 domain_invariant_violation`). A claimed `safety.providerCallsMade` is kept, because it is a fact about the run and not a gate; the ledger then declines to archive a transcript that records provider calls.

An archived session in `council_sessions` is an audit record: it never changes `evaluation_readiness.py`, score trust tiers, or rankings.

## Trust-tiered score ledger

### Trust tiers

| `trustTier` | Verified | Rankable | Candidate exec permitted by tier | Requires `scorerSha256` | Local boundary accepts |
| --- | :-: | :-: | :-: | :-: | :-: |
| `exact_classical` | yes | yes | no | no | yes |
| `trusted_rescore` | yes | yes | yes | **yes** | **no** (needs approved trusted boundary) |
| `local_simulator` | no | yes (diagnostic) | no | no | yes |
| `classical_heuristic` | no | yes (diagnostic) | no | no | yes |
| `advisory_council` | no | **no** | no | no | yes (quarantined from rankings) |
| `untrusted_candidate_claim` | no | **no** | yes | no | only when not claiming execution/provider calls |

Additional domain rules (`studio_ledger/domain.py`):

- `subjectKind="candidate"` requires `candidateSha256`; every score requires `configSha256` (64 lowercase hex), `backend`, non-empty `evidence` (≤1000 chars), finite `|metricValue| ≤ 1e+150`, and `direction` (`maximize` | `minimize`).
- `quantumHardwareUsed=true` is always rejected. On the local boundary, `executionAllowed=true`, `candidateCodeExecuted=true`, `providerCallsMade` (`>0` on runs, `true` on scores), and `trusted_rescore` are rejected. A council transcript whose `safety.providerCallsMade` is true is validated and then not archived.
- An `ok` run requires `workVerified=true` and `errorCount=0`; an `error` run requires `errorCode`. `durationMs` is `0..86,400,000`; `withinBudget` is derived from `latencyBudgetMs` when supplied.
- Rankings partition strictly by `(task_name, metric_name, trust_tier)`, order by direction (`-metric_value` for `maximize`, `+metric_value` for `minimize`), break ties by `(created_at, id)`, and exclude `advisory_council` and `untrusted_candidate_claim` (reported separately with counts and reasons). `optimality_gap = exact_reference - value` for `maximize` and `value - exact_reference` for `minimize`.
- Health summaries report observed run counts by status and kind, error events/rate, work-verified runs, budget pass/overrun counts, and `min`/`mean`/`max` wall-clock milliseconds — explicitly **not** load-test percentiles, and single runs are not benchmarks.

### Idempotency and storage

- Every run, score, and council session requires an `idempotencyKey` matching `^[A-Za-z0-9][A-Za-z0-9._:-]{7,127}$` (or matching `Idempotency-Key` header on REST).
- Content is normalized first (defaults applied, `withinBudget` / `optimalityGap` derived, `vetoedBy` sorted) and hashed with canonical JSON SHA-256 into `record_digest`. Same key + same digest returns the original record with `idempotentReplay: true`; same key + different content fails with **`409 idempotency_conflict`** without overwriting.
- Default `solve --record` keys look like `solve:{task}:{configDigest[:16]}:{obs12}:run`, `:solver`, `:qaoa-expected`, `:exact`, where `obs12` comes from the per-invocation observation UUID so a fresh solve appends a new observation while transport retries can converge.
- A solve bundle or a council bundle recorded under an explicit retry prefix treats wall time as a local measurement, not content: a re-timed retry of the same solve or transcript replays the stored rows, and only different content conflicts. `studio.py solve --record --idempotency-key KEY` uses that prefix; `POST /api/v1/solves` uses the request's `idempotencyKey`.
- SQLite runs in WAL mode with `foreign_keys=ON`; the database file is created `0600` inside a `0700` directory. Default path is `$STUDIO_LEDGER_DB` if set, else `.studio/ledger.sqlite3` (git-ignored).

## Worked offline example: `interval_scheduling_qaoa`

Run end-to-end against a temporary database:

```bash
export STUDIO_LEDGER_DB="$(mktemp -d)/ledger.sqlite3"
python3 studio.py solve tasks/interval_scheduling_qaoa --record --json
python3 studio.py council tasks/interval_scheduling_qaoa --intent local_solve --solve --record
python3 studio.py ledger rankings --task interval_scheduling_qaoa
python3 studio.py ledger health
python3 studio.py ledger score-summary --task interval_scheduling_qaoa
```

Observed deterministic solver output on this 8-variable instance (`B, D, F, H` → `01010101`):

| Quantity | Value | Trust tier / metric | Limiter |
| --- | --- | --- | --- |
| Best sampled bitstring objective | `23.0` | `local_simulator` / `objective` | Best-of-shots over 1,024 samples at chosen `(γ, β)` on a bounded angle grid (`576` evaluations) |
| Analytic angle expectation | `13.96989682411619` | `local_simulator` / `qaoa_expected_objective` | `p=1` expectation at selected angles, **not** the best sample |
| Sampled mean | `14.396484375` | Reported in `solver_summary` | Empirical mean of the 1,024 shots |
| Exact classical optimum | `23.0` (`01010101`) | `exact_classical` / `objective` | Exhaustive 8-variable reference; optimality gap of best sample = `0.0` |

Separating `qaoa_expected_objective` from `objective` prevents reading best-of-shots (`23.0`) as expected QAOA performance (`≈13.97`). Nothing here measures QPU behavior, multi-seed speedup, or quantum advantage: this is one deterministic classical CPU simulation run.

The accompanying `local_solve --solve` council returns `approve_local` (`consensusScore: 1.0`, `consensusIsAdvisory: true`, `vetoedBy: []`) **for the bounded offline path only**, while its `safety` block still reports `executionAllowed: false`. Switching `--intent candidate_execution` returns `blocked` with `critic` vetoing.

## Surface parity across CLI, local REST, and Spring sidecar

| Capability | CLI (`studio.py`) | Local workbench REST (`:8765`) | Spring sidecar (`:8081`) |
| --- | --- | --- | --- |
| Ledger stats / policy | `ledger stats` | `GET /api/v1/ledger/stats` | `GET /api/v1/ledger` |
| Server upsert / list / get | `ledger server-upsert --file F`, `servers [--server-key K]` | `PUT/POST/GET /api/v1/servers[/{key}]` | `PUT/POST/GET /api/v1/servers[/{key}]` |
| Run record / list | `ledger run-record --file F`, `runs` | `POST/GET /api/v1/runs` | `POST/GET /api/v1/runs[/{id}]` |
| Score record / list | `ledger score-record --file F`, `scores` | `POST/GET /api/v1/scores` | `POST/GET /api/v1/scores[/{id}]` |
| Tier-isolated rankings | `ledger rankings` | `GET /api/v1/scores/rankings` | `GET /api/v1/scores/rankings` |
| Score summary | `ledger score-summary` | `GET /api/v1/scores/summary` | `GET /api/v1/scores/summary` |
| Observed run health | `ledger health` | `GET /api/v1/health/summary` | `GET /api/v1/health/summary` (+ live `GET /api/v1/health`) |
| Declarative solve + record | `solve TASK --record` | `POST /api/v1/solves` | Records observations via `/runs` + `/scores` (does not run solvers) |
| Offline 5-seat deliberation | `council [TASK] [--solve] [--record]` | `POST /api/v1/council/deliberations` | Archives sessions via `POST /api/v1/council/sessions` |
| Model-seat deliberation | `council [TASK] --model-seats --allow-paid-model-calls` | — (terminal only) | — |
| Single-model prompt pack | `council [TASK] --prompt-pack` | `POST /api/v1/council/prompt-pack` | — (export from CLI/workbench) |
| Transcript validation + ingest | `council-ingest FILE` | `POST /api/v1/council/transcripts` | Envelope/invariant archive (`/council/sessions`); full transcript checks via CLI/workbench |
| List / fetch council sessions | `ledger councils [--transcripts] [--session-id ID]` | `GET /api/v1/council/sessions[/{id}]` | `GET /api/v1/council/sessions[/{id}]` |

`tests/test_openapi_contract.py` validates live workbench responses against `local_studio/web/openapi.yaml`; `tests/test_score_service_parity.py` checks enum, trust-rule, regex, DTO, DDL, JPA column-length, and config parity between the sidecar and `studio_ledger`; `mvn -f services/score-service/pom.xml verify` runs Flyway `V1` + Hibernate `validate` + MockMvc tests on H2 in CI.
