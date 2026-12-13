# Security policy

## Scope and current limitations

AlphaEvolve Studio is an experimental local workbench, not a hosted service. The local Java REST server is unauthenticated and should remain bound to loopback except in a trusted preview environment. Do not expose it publicly.

Candidate execution is fail-closed. Trusted scoring and adversarial isolation are approved on the evidence recorded in `docs/adversarial-evidence.json` and `docs/adversarial-evidence-ubuntu-24.04.json` (two Docker Engine versions, one pinned jail image); execution still requires Docker and a separate AlphaEvolve checkout on the host, and every gate is read again at run time. The upstream in-container evaluator must not be treated as a trustworthy score source. The council's model seats run only in the terminal: the key is read from an environment variable or a hidden prompt, never from a flag, and a transcript that records provider calls is not archived by the local ledger. The genetic/quantum prototypes are local research demos and do not provide a sandbox or provider integration.

## Reporting a vulnerability

Please do not publish exploit details, credentials, private task data, or proof-of-concept payloads in a public issue.

Use GitHub's **Private vulnerability reporting** for this repository if it is enabled. The maintainer should enable that repository setting. If it is unavailable, contact `@youssefkaroud` privately to arrange a disclosure channel before sending technical details. Do not send secrets or customer data.

There is currently no formal response-time SLA. Reports will be handled on a best-effort basis. Please include affected version/commit, impact, and minimal reproduction steps using synthetic data where possible.

## Safe testing boundary

Security tests must not make provider calls, incur API spend, run QPU jobs, or execute candidate code outside the documented isolated test harness. Never disable the readiness gate merely to test a live run.
