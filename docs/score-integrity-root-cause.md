# Score integrity: root cause and fix criteria

**Status:** root-cause analysis and design target only. The generic upstream evaluator has not been rewritten, no Docker integration test has run, and this document is not a security certification.

## Finding

The reviewed upstream checkout is `google-deepmind/alphaevolve` at `c42694909d50f92cb01c2d50916f022b1c7e74d1`. Its `DockerEvaluator` inserts candidate source into the same Python script and process as the wrapper, calls `evaluate()`, then prints a fixed separator and `json.dumps(result)`. The host collects the container's combined stdout/stderr and parses the separator from that log.

Studio's temporary-copy patch rejects zero or multiple separators. It blocks the reported *extra trailing separator* pattern, but it does not establish a trusted result channel. Candidate code shares the wrapper's module namespace: for example, it can shadow the global `print` used by the wrapper so the wrapper emits exactly one separator followed by forged JSON. `tests/test_result_parser_patch.py` now demonstrates that bypass without Docker. Replacing `json.dumps`, redirecting output, or mutating evaluator globals are related same-process risks.

More fundamentally, a generic `evaluate()` result containing a score is only a claim from the code being evaluated. A delimiter, JSON schema, pipe, or file does not independently prove that score is correct. Docker isolation can help contain code; it does not by itself make a candidate-authored score trustworthy.

## Existing upstream proposal

As of 2026-12-06, upstream [PR #2](https://github.com/google-deepmind/alphaevolve/pull/2) is open and not merged. It proposes a fresh random token per evaluation and parsing after the first token. This is a useful fail-closed mitigation for the reported predictable-token/`atexit` attack, but it is not a root-cause fix. A candidate can shadow global `print`, echo the token when the wrapper prints it, then substitute forged JSON on the wrapper's next print. `tests/test_result_parser_patch.py` models this parser behavior; it is not an integration test against the PR branch or Docker. AlphaEvolve Studio does not claim to have supplied or fixed the upstream issue.

## Root-cause target architecture

1. **Separate candidate output from score.** Candidate code should implement a task operation such as `solve(input)` and return candidate data/artifacts, not `scores_to_maximize`.
2. **Keep the scorer trusted and separate.** A task-specific scorer, maintained by the task author, runs in the trusted controller process and is not imported from or mounted as candidate-writable code.
3. **Recompute the objective.** The controller treats candidate output as untrusted data, validates its exact schema, checks task constraints, and independently computes every metric. Reject malformed, non-finite, missing, or out-of-range values. Never promote a score merely because candidate code returned or printed it.
4. **Use a narrow execution boundary.** Run candidate code in a least-privilege, resource-limited, network-disabled sandbox. Logs are diagnostics only. A structured transport may carry candidate *data* to the scorer, but it is not itself the scoring authority.
5. **Prevent test overfitting.** Use task-appropriate randomized or hidden validation cases, while recording seeds and inputs needed for reproducibility. Keep the final acceptance set outside the candidate's writable source tree.
6. **Record provenance.** Bind each score to hashes of the candidate, trusted scorer, test data/seed, and evaluator/runtime configuration. Re-score the selected candidate independently before promotion.

## Acceptance tests before calling this fixed

- The existing `print`-override example emits one separator and a forged score; the trusted scorer must ignore that claimed score and compute from candidate output.
- Extra/missing delimiters, arbitrary stdout/stderr, redirected streams, and malformed JSON must not alter the score.
- A candidate that returns a fabricated high score without valid task output must be rejected or receive the independently computed score.
- Invalid shapes, constraint violations, `NaN`, infinities, and missing fields must fail closed.
- A Docker integration test must run the attack cases through the actual configured container and verify the host-side score, not just unit-test a parser.
- The test must not call a model or provider API.


## Measured isolation primitives (this sandbox, 2026-12-08)

Probed directly rather than assumed, because gate 2 needs a *real* boundary, not a parser test:

| Primitive | Available | Evidence |
| --- | --- | --- |
| Docker / Podman / nerdctl / runc | **No** | not on `PATH`, no daemon |
| User namespaces (unprivileged) | **Yes** | `unshare --user --map-root-user id` → `uid=0(root)` |
| PID / mount / UTS / IPC / net namespaces | **Yes** | combined `unshare` succeeded |
| Network namespace (kernel-level egress block) | **Yes** | `Errno 101 Network is unreachable`, DNS `gaierror -3` |
| tmpfs + mount + chroot jail | **Yes** | minimal rootfs built and entered |
| `prlimit` address-space / nproc / nofile / cpu | **Yes** | `MemoryError` at 496 MiB against a 512 MiB cap |
| `PR_SET_NO_NEW_PRIVS` | **Yes** | `prctl` returned 0 |
| cgroup v2 subtree control | **No** | `Permission denied` on `/sys/fs/cgroup` (not delegated) |
| seccomp filter installed | Not needed yet | no filter library; `NoNewPrivs=1` set |

Consequence: memory/PID limits must come from `prlimit` (per-process rlimits), not cgroups,
because cgroup delegation is unavailable here. A `prlimit` cap is a per-process limit, so a
candidate that forks can multiply total memory; the PID-namespace + combined caps make this
bounded and detectable, and it is recorded as a residual limitation rather than claimed solved.

## Implemented: `studio_trusted` and `studio_isolation` (2026-12-08)

The architecture above is now code, not a plan. Two packages implement it:

### `studio_trusted` — candidate output is data, never a score

- `studio.solution/v1` envelope: `{schema, solution:{...}, notes}`. The contract
  contains **no** score field, and `FORBIDDEN_SCORE_FIELDS` (`score`, `scores`,
  `fitness`, `objective_value`, `metrics`, `reward`, …) makes an attempted score
  injection an *unknown field* → fail closed.
- Strict parser: single JSON object, exact schema, bounded size/keys/notes,
  finite numbers only (NaN/Infinity rejected), nested objects rejected.
- `ScorerProtocol`: a task-owned scorer running in the **controller** process
  recomputes every metric from the instance. It validates indices itself and
  never reads a value the candidate supplied.
- Provenance binds `candidateSha256`, `scorerSha256`, `taskSha256`, `policy`,
  optional `seed`, and `solutionSha256`, so a score cannot be transplanted.

### `studio_isolation` — real boundary, proven per run

Backends: `namespaces` (user/PID/mount/UTS/IPC/net namespaces, tmpfs chroot,
rlimits, `no_new_privs`) and `docker` (`--network none`, read-only root,
`--cap-drop ALL`, memory/PID caps). **A backend is only reported available if a
live hostile probe was contained**, and a run whose boundary is unverified is
refused rather than scored.

### Evidence, and how the gates read it

`python3 -m studio_trusted.adversarial --json docs/adversarial-evidence.json`
runs a 14-case attack matrix. `evaluation_readiness.py` now requires **both**
the authorship declaration **and** a passing evidence report naming the specific
cases; either alone leaves the gate closed, and deleting the evidence re-closes
it. Tested in `tests/test_readiness_evidence.py`.

Gate status: `trusted-scoring` opened on 2026-12-08; `isolation-integration`
opened on 2026-12-13 on the Docker reports committed at
`docs/adversarial-evidence.json` and `docs/adversarial-evidence-ubuntu-24.04.json`
(GitHub Actions run `49085860097`: all nine escape attempts blocked and 14 of 14
cases safe on the `docker` backend under cgroup limits, on Docker Engine 29.4.2
and on Docker Engine 28.0.4).

### What this does and does not establish

Established, on this host, by executed tests: forged JSON scores, forged
delimiter scores, fabricated scores without a solution, stdout noise, wrong
schema, NaN, redirected streams, host-file reads, network egress, workspace
writes, and crashes are all contained; the honest candidate is scored by the
controller at 30.0 against a computed optimum of 30.0.

**Not established:** `studio_trusted` still does not replace the upstream
evaluator's score channel: the database keeps the evaluator's number. Since
2026-12-10 every such number is compared with a controller recomputation
during the run (`studio_trusted/divergence.py`): `enforce` rejects a
candidate whose claim exceeds the controller score, and each comparison is
recorded in `runs/latest_divergence.jsonl`. The recomputation is capped at
300 s and uses the standard library only. On this host `docker-runtime` is
absent, so the local backend is namespaces with per-process rlimits rather
than cgroup caps, and a forking candidate can multiply its allowance; the
committed Docker reports show cgroup caps on two Docker Engine versions.
Kernel exploits are out of scope for every userspace backend — only a separate
VM addresses that.

## Current boundary and next step

This architecture is task-specific; it cannot be safely retrofitted into the upstream generic `evaluate() -> scores` contract by changing delimiter parsing alone. For Studio's existing AlphaEvolve-compatible tasks, keep the parser patch labelled defense-in-depth and independently validate results. A real fix requires a task contract plus evaluator/controller change, with the acceptance tests above. Until then, do not describe the evaluator as resistant to adversarial candidates.
