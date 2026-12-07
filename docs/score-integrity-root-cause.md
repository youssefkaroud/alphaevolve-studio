# Score integrity: root cause and fix criteria

**Status:** root-cause analysis and design target only. The generic upstream evaluator has not been rewritten, no Docker integration test has run, and this document is not a security certification.

## Finding

The reviewed upstream checkout is `google-deepmind/alphaevolve` at `c42694909d50f92cb01c2d50916f022b1c7e74d1`. Its `DockerEvaluator` inserts candidate source into the same Python script and process as the wrapper, calls `evaluate()`, then prints a fixed separator and `json.dumps(result)`. The host collects the container's combined stdout/stderr and parses the separator from that log.

Studio's temporary-copy patch rejects zero or multiple separators. It blocks the reported *extra trailing separator* pattern, but it does not establish a trusted result channel. Candidate code shares the wrapper's module namespace: for example, it can shadow the global `print` used by the wrapper so the wrapper emits exactly one separator followed by forged JSON. `tests/test_result_parser_patch.py` now demonstrates that bypass without Docker. Replacing `json.dumps`, redirecting output, or mutating evaluator globals are related same-process risks.

More fundamentally, a generic `evaluate()` result containing a score is only a claim from the code being evaluated. A delimiter, JSON schema, pipe, or file does not independently prove that score is correct. Docker isolation can help contain code; it does not by itself make a candidate-authored score trustworthy.

## Existing upstream proposal

As of 2026-12-06, upstream [PR #2](https://github.com/google-deepmind/alphaevolve/pull/2) is open and not merged. It proposes a fresh random token per evaluation and parsing after the first token. This is a useful fail-closed mitigation for the reported predictable-token/`atexit` attack, but it is not a root-cause fix. A candidate can shadow global `print`, echo the token when the wrapper prints it, then substitute forged JSON on the wrapper's next print. `tests/test_result_parser_patch.py` models this parser behavior; it is not an integration test against the PR branch or Docker. See [`upstream-recognition-plan.md`](upstream-recognition-plan.md) for a proposed, unsent maintainer follow-up.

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

## Current boundary and next step

This architecture is task-specific; it cannot be safely retrofitted into the upstream generic `evaluate() -> scores` contract by changing delimiter parsing alone. For Studio's existing AlphaEvolve-compatible tasks, keep the parser patch labelled defense-in-depth and independently validate results. A real fix requires a task contract plus evaluator/controller change, with the acceptance tests above. Until then, do not describe the evaluator as resistant to adversarial candidates.
