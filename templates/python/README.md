# Generic Python AlphaEvolve task

- `program.py` contains one `EVOLVE-BLOCK` and a protected `evaluate()`.
- `task.yaml` selects the objective and model-call budget.
- `requirements.txt` defines the isolated Docker evaluator environment.

Run from the studio root:

```bash
PYTHON_BIN=/path/to/venv/bin/python \
bash run_secure.sh tasks/my_task --repo /path/to/alphaevolve --budget 40 --allow-paid-model-calls
```

Replace the example objective with your own deterministic metric. Keep runtime bounded and validate every promoted candidate independently.
