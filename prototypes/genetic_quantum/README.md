# Local genetic-AI and quantum-interface prototype

**Status:** research prototype; internal, local-only, no provider integration.

This package is deliberately separate from `studio.py` and the AlphaEvolve task runner. It uses only the Python standard library. It contains no LLM client, provider SDK, network code, credentials, or actual quantum-hardware adapter.

## What it demonstrates

1. **Deep neuroevolution:** a small real-valued genetic algorithm evolves all 37 weights and biases in a two-hidden-layer `2-4-4-1` tanh network. The four XOR examples are a fixed toy training set; there is no separate validation set. This verifies the basic encoding/selection/crossover/mutation loop, not general learning, robustness, or useful-scale deep learning.
2. **Quantum-classical interface:** `quantum.py` defines a provider-neutral QAOA backend protocol, a typed Max-Cut problem, a sample-and-metadata result contract, independent validation of measured scores, and a local statevector simulator for tiny graphs. The statevector is computed classically and is **not** a QPU execution.
3. **A separate hardware-consent hook:** a backend marked `hardware` is rejected before invocation unless `hardware_authorized=True`. That flag is only a local policy hook; a real integration would need a separate per-run operator approval, provider access controls, and explicit cost controls. No real hardware adapter is included, and passing the flag to this prototype cannot cause a provider job.

The quantum interface returns bitstring counts. The trusted caller recomputes the Max-Cut objective from those counts rather than accepting a backend-supplied objective as authoritative. In a production evaluator, the trusted scorer and candidate code would still need a stronger process and permissions boundary; this prototype is not a sandbox or a fix for the Studio runner's score-integrity issue.

## Run locally

From the Studio directory:

```bash
# Evolve a tiny MLP using only a deterministic local CPU program.
python3 -m prototypes.genetic_quantum neuroevolve --seed 7

# Simulate p=1 QAOA for a three-node triangle using an exact local statevector.
python3 -m prototypes.genetic_quantum qaoa-demo --seed 7 --shots 2048

# Run the full offline test suite.
python3 -m unittest discover -s tests -v
```

Both commands emit JSON. The QAOA output explicitly says `classical-statevector-simulation-not-qpu`, reports no hardware job ID, and makes no quantum-advantage claim.

## Known limits / next experiments

- XOR has four points and the genome is only 37 floating-point values; do not generalize the result to foundation-model training.
- The statevector simulator is exponential in node count and intentionally rejects graphs above 12 nodes. Its small size is for interface testing only.
- There are no provider-specific credentials, SDKs, service calls, hardware costs, or hardware measurements in this prototype.
- Before a hardware adapter, add a provider-neutral job lifecycle (submit/status/cancel), calibration/transpilation metadata, cost estimation and enforcement, shot/error bars, retry behavior, data-retention review, and hardware-noise tests. Require a separate explicit QPU authorization; it is not covered by the model/API consent gate.
- Any performance comparison must include exact/classical baselines, repeated seeds, a held-out benchmark, end-to-end latency and cost, and the same budget for quantum and classical methods. A local statevector result is not evidence of a quantum advantage.
