# Support

This project is a local-first toolkit. It does not provide hosted accounts, a public evaluation service, paid support, or a model-provider help desk.

- **Usage questions and reproducible bugs:** open a GitHub issue with the command/screen, expected behavior, observed behavior, and a minimal synthetic reproduction.
- **Feature proposals:** open an issue first for substantial changes, especially anything involving execution, scoring, provider access, or quantum hardware.
- **Security concerns:** follow [`SECURITY.md`](SECURITY.md); do not include exploit details in public issues.
- **Environment:** Python 3.11+ and JDK 11+ for the local workbench. Node.js 22+ is needed for the documented Newman/OpenAPI checks.

Do not attach API keys, private source, customer data, proprietary prompts, or full logs to public issues. Candidate execution remains disabled until every readiness gate passes. Trusted scoring and adversarial isolation have passed; a host still needs Docker and a separate AlphaEvolve checkout.
