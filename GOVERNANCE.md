# Project governance

## Project identity and scope

This repository is the official public home of the **independent AlphaEvolve Studio project**, maintained by [`@youssefkaroud`](https://github.com/youssefkaroud). It is not affiliated with, endorsed by, or maintained by Google DeepMind. Upstream recognition, if ever granted, is a separate maintainer decision.

The project is a local-first, single-user workbench for task scaffolding, static validation, request previews, and research prototypes. It is not a hosted evaluation service. Candidate execution remains blocked until every readiness gate passes: trusted scoring and adversarial isolation have passed review, and the host still needs Docker and a separate AlphaEvolve checkout.

## Maintainers and decisions

- Initial maintainer: [`@youssefkaroud`](https://github.com/youssefkaroud).
- Maintainers triage issues, review and merge pull requests, publish releases, and maintain project policies.
- Changes are proposed publicly through issues or pull requests. The maintainer records material scope, API, and safety decisions in the relevant issue/PR or documentation.
- The project currently has a single maintainer. Adding maintainers, changing ownership, or transferring the repository should be documented in a governance change and reflected in GitHub settings.
- Safety-sensitive changes—especially anything affecting evaluation gates, scoring, secret handling, isolation, or provider access—require explicit design discussion and tests. Do not weaken the fail-closed gates to make a demo appear functional.

## Releases

- Until 1.0, releases are experimental and may change incompatibly.
- A release should have a version tag, a concise changelog entry, reproducible test results, reviewed third-party notices, and a clear statement of what is and is not enabled.
- Source publication does not certify evaluator security, permit candidate execution, authorize paid model use, or imply upstream endorsement.

## Repository settings to maintain

The maintainer should enable branch protection for `main`, require the CI checks before merge, enable GitHub private vulnerability reporting, and keep workflow permissions read-only unless a documented workflow needs more. Do not add hosted previews that expose the unauthenticated local REST service or execute untrusted candidates.
