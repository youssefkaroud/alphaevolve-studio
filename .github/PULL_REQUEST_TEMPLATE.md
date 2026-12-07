## Summary

Describe the problem and the focused change.

## Validation

- [ ] `python3 -m unittest discover -s tests -v`
- [ ] `python3 studio.py validate`
- [ ] Relevant shell, JavaScript, REST, or OpenAPI checks
- [ ] State any checks not run and why

## Safety, data, and claims

- [ ] Candidate execution remains fail-closed; no readiness gate was weakened.
- [ ] No API key or provider call was added to browser/REST code.
- [ ] No secrets, proprietary prompts, customer data, or private run logs are included.
- [ ] Genetic/quantum claims match the tests; simulator results are labeled classical and no unmeasured advantage is claimed.
- [ ] New third-party code/assets and their license/attribution are documented.

## User impact and migration

Describe any behavior, compatibility, documentation, or setup changes.
