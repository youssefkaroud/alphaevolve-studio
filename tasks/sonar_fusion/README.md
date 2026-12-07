# Robust sensor fusion task

This standard-library-only example evolves `accept_sample(index, raw_cm)` inside
the marked evolve block. The protected evaluator creates reproducible Gaussian
noise, outliers, changing true distances, and batch-boundary conditions.

The baseline deliberately includes five samples per batch; it is a starting
point, not the intended optimum. Metrics penalize both estimation error and
empty batches. This task is a reusable algorithm benchmark: it does not modify
the firmware or claim a hardware calibration.

From the Studio root, dry-run the included task against a separate clone of the official repository:

```bash
python3 run_task.py tasks/sonar_fusion --repo /path/to/alphaevolve --dry-run
```

Run it from a trusted terminal. If using a virtual environment, set `PYTHON_BIN` to its interpreter:

```bash
PYTHON_BIN=/path/to/venv/bin/python \
  bash run_secure.sh tasks/sonar_fusion \
  --repo /path/to/alphaevolve --budget 40 --allow-paid-model-calls
```

A dry run or local evaluator pass is not evidence of a completed model-driven
AlphaEvolve run. Inspect `runs/latest_run.log` and independently re-score any
candidate before integration.
