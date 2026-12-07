# Deep-learning AlphaEvolve task

This template evolves a small PyTorch MLP on a fixed synthetic regression problem. It is a starting point, not a trained deliverable.

Recommended run:

```bash
PYTHON_BIN=/path/to/venv/bin/python \
bash run_secure.sh tasks/my_dl_task --repo /path/to/alphaevolve \
  --budget 40 --eval-timeout 600 --eval-memory 4g --allow-paid-model-calls
```

Before using real data:

1. Replace the synthetic tensors with a fixed training/validation split.
2. Keep the final test set untouched until human review.
3. Set seeds and thread counts for reproducibility.
4. Bound epochs, candidate runtime and memory.
5. Record the metric, complexity and failure rate.
6. Revalidate the selected candidate in your normal training pipeline.

The official Docker evaluator is CPU-only by default. GPU execution requires NVIDIA Container Toolkit and a custom evaluator change; it is not enabled by this template. The first Docker build may download a large PyTorch CPU wheel.
