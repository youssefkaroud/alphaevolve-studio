# Third-party notices

## Google DeepMind AlphaEvolve evaluator parser

`run_task.py` contains a short source-text fragment adapted from the `DockerEvaluator._parse_result` method in Google DeepMind's AlphaEvolve repository. The fragment is used to identify the reviewed upstream parser and patch a temporary copy; the upstream checkout is not modified.

- Source: <https://github.com/google-deepmind/alphaevolve/blob/c42694909d50f92cb01c2d50916f022b1c7e74d1/src/components/evaluator_client.py>
- Copyright: 2026 Google LLC
- Original licence: Apache License, Version 2.0
- Studio modification: reject zero or multiple result separators rather than selecting the last stdout segment.

The Apache License, Version 2.0 text is included in `LICENSE`. AlphaEvolve Studio is an independent project and is not affiliated with, endorsed by, or maintained by Google DeepMind. This repository is the official public home of the independent Studio project, not an official Google DeepMind product.
