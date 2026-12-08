# Third-party notices

## Google DeepMind AlphaEvolve evaluator parser

`run_task.py` contains a short source-text fragment adapted from the `DockerEvaluator._parse_result` method in Google DeepMind's AlphaEvolve repository. The fragment is used to identify the reviewed upstream parser and patch a temporary copy; the upstream checkout is not modified.

- Source: <https://github.com/google-deepmind/alphaevolve/blob/c42694909d50f92cb01c2d50916f022b1c7e74d1/src/components/evaluator_client.py>
- Copyright: 2026 Google LLC
- Original licence: Apache License, Version 2.0
- Studio modification: reject zero or multiple result separators rather than selecting the last stdout segment.

The Apache License, Version 2.0 text is included in `LICENSE`. AlphaEvolve Studio is an independent project and is not affiliated with, endorsed by, or maintained by Google DeepMind. This repository is the official public home of the independent Studio project, not an official Google DeepMind product.

## pstack workflow concepts (`backnotprop/pstack`)

`studio_council/principles.py` (entries marked `origin="pstack-adapted"`) and the deliberation protocol in `studio_council/` adapt workflow ideas from `pstack`: rubric-first framing, independent specialist briefs, adversarial cross-review that drops unproven challenges, explicit "not necessary" judgments, idempotent operations, numbers explained with run count/spread/limiter, and principle citations that are valid only when tied to concrete evidence and a decision changed. The principle texts, seat rules, schemas, and code in Studio were written for this project; no `pstack` source file is copied into the runtime.

- Source: <https://github.com/backnotprop/pstack>
- Copyright: (c) 2026 Lauren Tan
- Licence: MIT License

MIT License text:

```text
MIT License

Copyright (c) 2026 Lauren Tan

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## Swagger UI distribution (`swagger-ui-dist` 5.36.0)

`local_studio/web/swagger/vendor/` vendors selected, unmodified files from the npm package `swagger-ui-dist@5.36.0` so `/docs` works offline under `default-src 'self'` without `npm install` or CDN access:

- `swagger-ui-bundle.js`
- `swagger-ui-bundle.js.LICENSE.txt` (bundled dependency license notices)
- `swagger-ui.css`
- `LICENSE` (Apache License, Version 2.0)
- `NOTICE`

- Upstream: <https://github.com/swagger-api/swagger-ui>
- Registry tarball: <https://registry.npmjs.org/swagger-ui-dist/-/swagger-ui-dist-5.36.0.tgz>
- Tarball SHA-1: `d5805b115efd5406d8d3987096fcf6b31519f590`
- Copyright: 2020-2021 SmartBear Software Inc. (and bundled dependency authors listed in `swagger-ui-bundle.js.LICENSE.txt`)
- Licence: Apache License, Version 2.0

Per-file SHA-256 digests and the tarball SHA-512 SRI are recorded in `local_studio/web/swagger/vendor/PROVENANCE.json` and verified byte-for-byte by `tests/test_openapi_contract.py`. Upstream `LICENSE`, `NOTICE`, and `swagger-ui-bundle.js.LICENSE.txt` are preserved verbatim in `local_studio/web/swagger/vendor/`. `swagger-ui-standalone-preset.js`, OAuth redirect pages, source maps, and favicons are intentionally omitted because Studio renders a same-origin spec with `BaseLayout` and uses no OAuth flow. `local_studio/web/swagger/index.html`, `assets/swagger-init.js`, and `assets/docs.css` are Studio-authored files under the project's Apache-2.0 license.
