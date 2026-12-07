# Weighted Scheduling

This template adds a combinatorial-optimization domain to Studio. The candidate
chooses job indices from deterministic weighted-interval scenarios. Intervals
are half-open, so adjacent jobs are compatible. The protected evaluator checks
for duplicate, out-of-range, overlapping, or malformed selections and compares
the candidate's reward with an exact dynamic-programming reference.

The included value-per-duration heuristic is a valid baseline, not an optimal
solution. `schedule_quality` is the mean reward ratio across 16 fixed cases;
`validity` tracks whether each returned schedule is structurally valid. The
benchmark is deterministic and uses only the Python standard library.

Create a named task from this template:

```bash
python3 studio.py new scheduling_demo --type scheduling
```

Run offline checks without Docker, an API key, or model calls:

```bash
python3 studio.py validate templates/scheduling
python3 -m unittest discover -s tests -v
```

A local evaluator score is not a security guarantee. Candidate code and score
serialization remain in the upstream evaluator's execution path; see the root
README's evaluator-integrity caveat. Do not spend on a live run unless separately
authorized and configured with a provider-side spending limit.
