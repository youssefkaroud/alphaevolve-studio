# Postman and Swagger/OpenAPI REST API checks

This folder contains a Postman v2.1 collection for the local Studio REST API. Its tests are safe smoke/contract checks: they use synthetic data, perform static validation on an existing task, verify the request-preview behavior, confirm that credential fields are rejected, and assert that candidate evaluation remains blocked. They make no provider call, do not run candidate code, and do not create task files.

## Run with Newman (Postman's collection runner)

Start Studio locally with its default loopback bind, then run from the repository root:

```bash
npx --yes newman@6.2.1 run postman/AlphaEvolve-Studio-Local.postman_collection.json \
  --env-var 'baseUrl=http://127.0.0.1:8765' \
  --reporters cli
```

The collection's built-in `baseUrl` is `http://127.0.0.1:8765`. Override it only when testing a trusted server you are authorized to reach. Postman Desktop runs on your own machine, so `127.0.0.1` refers to that machine; set `baseUrl` to the reachable trusted preview origin if the server is remote. This service is unauthenticated and must not be exposed to a public or untrusted network. No API key belongs in the collection or environment.

## Validate the Swagger/OpenAPI contract

The contract is `local_studio/web/openapi.yaml` and is also served at `/openapi.yaml`. Validate it with the Redocly OpenAPI CLI:

```bash
npx --yes @redocly/cli lint --extends minimal \
  --skip-rule operation-2xx-response \
  local_studio/web/openapi.yaml
```

The one skipped style rule is intentional: `/evaluations` has no success response by design—it returns HTTP 423 while safety gates are closed, and remains terminal-only if they later pass. The Newman collection also fetches `/openapi.yaml` and checks that the served document includes the expected OpenAPI version and core route declarations. Redocly validates the OpenAPI contract; Newman exercises live local REST behavior.
