# Vercel HTTPS proxy for the read-only Studio MCP server

`api/index.mjs` is the dependency-free Web Standard function used by the Vercel deployment. `server.mjs` is an optional local Node adapter for the same handler. The deployment uses Vercel's `framework: null` API-function route and rewrites only `/`, `/healthz`, and `/mcp` to that function. The rewrite carries the allowed public path in `__arena_path`; the handler validates it and removes it before forwarding.

The handler exposes only those paths and forwards these request headers when present:

- `Authorization`
- `Content-Type`
- `Accept`
- `Mcp-Session-Id`
- `Last-Event-Id`
- `Mcp-Protocol-Version`

It does not forward cookies, Host, Origin, or arbitrary headers. It does not read, log, or store the bearer token. Set `ARENA_MCP_UPSTREAM` to the Arena server's HTTP(S) origin, without `/mcp`.

The function returns `502` with `upstream_unreachable` if the upstream cannot be reached. It returns `401` from the Arena server when authorization is missing or invalid; that is different from a proxy connectivity failure.

## Local proxy test

Start the read-only MCP server on `127.0.0.1:8000`, then run:

```bash
ARENA_MCP_TOKEN='replace-with-a-long-random-token' node mcp_server/vercel_proxy/test-proxy.mjs
```

Set `ARENA_MCP_UPSTREAM` to override the default `http://127.0.0.1:8000` upstream. Without `ARENA_MCP_TOKEN`, the test exits successfully with a skip message so it is safe to run in CI; it does not read a local token file.
