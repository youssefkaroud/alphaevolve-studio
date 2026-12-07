# Upstream recognition plan

**Status:** local upstream-contribution preparation; no upstream issue comment or pull request had been made as of 2026-12-06.

## Current upstream state (reviewed 2026-12-06)

- Upstream issue [#1](https://github.com/google-deepmind/alphaevolve/issues/1) reports the fixed-separator, last-segment score-forgery attack.
- Upstream PR [#2](https://github.com/google-deepmind/alphaevolve/pull/2) is **open, not merged**. Its proposed mitigation creates a fresh random token per evaluation and parses after the first token. The PR's own report calls out a residual risk: the token is present in the mounted script and can be read by candidate code.
- Studio now has a no-Docker test modelling that proposed first-token parser. A candidate `print` override can echo the wrapper's first print argument (the token) and replace the second print argument with forged JSON. The parser then accepts that JSON. This demonstrates a same-process namespace issue; the test models the proposal's parser semantics and is not a full integration test of PR #2.
- Upstream `CONTRIBUTING.md` requires a Contributor License Agreement for contributions and says submissions require review: <https://github.com/google-deepmind/alphaevolve/blob/main/CONTRIBUTING.md>.

## Recommended upstream approach

1. Do **not** open a duplicate issue/PR for the already-reported fixed-separator exploit.
2. First coordinate on the existing PR #2 by asking maintainers whether they want a regression for the wrapper-global `print` override. Do not claim this local simulation is a full upstream integration test.
3. Separate the narrow, fail-closed separator mitigation from a complete score-integrity solution. A random token and first-separator parsing can reduce delimiter spoofing, but an independently trusted, task-specific scorer is needed if candidate-supplied scores must not be trusted.
4. If maintainers want code, prepare a focused change in a fork, test the real `_build_script` and `_parse_result` through the actual `apply_diffs` path, and run Docker integration tests where available. Do not merge or advertise it as upstream until maintainers review and accept it.
5. Before contributing, confirm that all submitted code is yours or appropriately licensed and review the upstream CLA requirements. Studio's Apache-2.0 choice applies only to Studio-authored material and remains conditional on rights review.

## Draft maintainer follow-up (not sent)

> Thanks for the random-token/first-separator mitigation in PR #2. I modeled a same-process case that appears to remain: candidate code defines a global `print` function; when the wrapper later prints the separator, the function echoes that first argument, then replaces the wrapper's JSON print with a forged score. The modeled first-token parser accepts it because the output still contains exactly one token followed by valid JSON. Could we add this as a regression against the real `_build_script`/`_parse_result` path? Longer term, should the evaluator move scoring into a trusted task-specific scorer outside the candidate process? I have not run this against Docker or the actual PR branch, so this is a request to verify the case, not a claim of a demonstrated upstream exploit.
