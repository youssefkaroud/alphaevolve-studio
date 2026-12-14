# Contributing

Thanks for helping improve AlphaEvolve Studio. This is an independent, local-first project; see [`GOVERNANCE.md`](GOVERNANCE.md) for ownership and scope. Contributions do not imply Google DeepMind affiliation or endorsement.

## Before opening a pull request

- For substantial changes, open an issue first to agree on scope and safety implications.
- Keep examples synthetic. Do not include credentials, customer data, proprietary prompts, private task files, or unreviewed run logs.
- Preserve the local-only browser/API boundary: no model keys in the web client, no browser-initiated provider calls, and no public deployment of the unauthenticated local server.
- Do not enable candidate execution or weaken readiness checks. Trusted scoring and Docker-backed adversarial isolation remain required first.
- Label genetic/neuroevolution and quantum-interface work as experimental. The current QAOA example is a classical statevector simulation, not a QPU run or evidence of quantum advantage.
- Add or update tests and documentation. Disclose third-party code/assets and verify that you have rights to contribute them; update `THIRD_PARTY_NOTICES.md` when appropriate.

## Local checks

Use Python 3.11+, JDK 11+, and Node.js 22+ for the complete local check set. No provider key or Docker daemon is required for these checks.

```bash
python3 -m pip install -e ".[dev]"  # console script, pytest, ruff and mypy
python3 -m pytest tests -q          # preferred
python3 -m unittest discover -s tests  # unittest-compatible fallback
python3 studio.py validate
python3 -m ruff check .             # linter
python3 -m ruff format --check .   # formatter
python3 -m mypy                     # type checker; scope is [tool.mypy] in pyproject.toml
bash -n run_secure.sh run_local_studio.sh run_java_studio_client.sh \
  services/score-service/run_score_service.sh
node --check local_studio/web/assets/studio.js
node --check local_studio/web/swagger/assets/swagger-init.js
npx --yes newman@6.2.1 run postman/AlphaEvolve-Studio-Local.postman_collection.json \
  --env-var 'baseUrl=http://127.0.0.1:8765' --reporters cli
npx --yes @redocly/cli@2.87.0 lint --extends minimal \
  --skip-rule operation-2xx-response local_studio/web/openapi.yaml
```

For the Postman/Newman command, start Studio first with `STUDIO_LEDGER_DB="$(mktemp -d)/ledger.sqlite3" ./run_local_studio.sh` (see [`postman/README.md`](postman/README.md)); the 21-request collection is safe to re-run against that database. The evaluation request is expected to return HTTP 423. The one skipped Redocly style rule reflects that the fail-closed evaluation endpoint intentionally has no success response.

If you change `services/score-service/`, also run its JDK 17 + Maven check (required in CI):

```bash
mvn -B -f services/score-service/pom.xml verify
```

Changes to shared enums, trust-tier rules, identifier rules, or ledger columns must keep `studio_ledger/`, `local_studio/web/openapi.yaml`, and the sidecar in sync: `tests/test_openapi_contract.py` and `tests/test_score_service_parity.py` fail on drift, and `local_studio/web/swagger/vendor/` files are hash-pinned in `PROVENANCE.json`. Do not commit `.studio/`, `*.sqlite3*`, `tasks/*/runs/`, `target/`, or `services/score-service/data/`.

## Pull request expectations

- Explain the problem, change, tests, and user-visible impact.
- Keep changes focused and reviewable; do not bundle unrelated experiments.
- Do not claim trusted candidate scores, model improvement, quantum advantage, or security properties that the tests do not establish.
- A maintainer review is required before merge. A passing test suite alone is not evaluator-security approval.

The project has not established a separate contributor license agreement. Contributions must be original or properly licensed, and maintainers may request rights clarification before merging.

## Accessibility

UI changes should preserve the properties listed in [`ACCESSIBILITY.md`](ACCESSIBILITY.md). If you change markup, re-check the measured table there and update it.
