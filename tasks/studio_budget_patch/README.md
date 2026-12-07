# Studio self-improvement: task-budget patcher

This bounded AlphaEvolve task targets the pure `update_budget_text(text, budget)` helper used by `run_task.py`. The objective is to change exactly the top-level `budget.num_llm_calls` value while preserving all other YAML text, comments and line endings, and to reject invalid budgets or missing targets.

The evaluator is standard-library-only and outside the `EVOLVE-BLOCK`. Its correctness suite covers 64 generated valid configurations and 12 invalid-input cases, including nested decoys, malformed values, duplicate targets and section boundaries. The current seed passes all 76 cases locally (score 1.0), so there is no correctness headroom; no model-driven search or improvement is demonstrated. Add a meaningful, separately validated objective before paying for an evolution run. Any promoted candidate must be reviewed, copied into `run_task.py` manually, and retested with the Studio regression suite. Do not modify or bypass the evaluator.

No model-driven run has been performed. The task is prepared for local evaluation only. The Studio runner's temporary-copy patch rejects multiple result separators, which blocks the reported trailing-output spoof pattern; it does not fix the root cause. Candidate code and wrapper share one Python process, so a candidate can override global `print` and forge a result with exactly one separator. A no-Docker test also models that bypass against the random-token/first-split parser proposed in the currently open upstream [PR #2](https://github.com/google-deepmind/alphaevolve/pull/2). No Docker integration test has run. See the root README and [`../../docs/score-integrity-root-cause.md`](../../docs/score-integrity-root-cause.md). Live model runs now require `--allow-paid-model-calls`, but that is only an explicit-consent interlock, not a spending cap. No API/model spend is authorized for this project yet; any future live run also requires a provider-side spend limit and a verified model identifier. The configured five-step limit does not guarantee zero cost.

From the Studio root, first perform a no-model dry run against a separate official checkout:

```bash
python3 run_task.py tasks/studio_budget_patch --repo /path/to/alphaevolve --dry-run
```

A seed evaluation can then be run through the configured Docker evaluator without an LLM call:

```bash
bash run_secure.sh tasks/studio_budget_patch --repo /path/to/alphaevolve --eval-only
```
