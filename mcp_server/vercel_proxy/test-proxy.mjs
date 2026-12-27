import assert from "node:assert/strict";

import handler from "./api/index.mjs";

const token = process.env.ARENA_MCP_TOKEN;
if (!token) {
  console.log("VERCEL_PROXY_LOCAL_REAL_UPSTREAM_TEST_SKIP: set ARENA_MCP_TOKEN and start the MCP server on 127.0.0.1:8000");
  process.exit(0);
}
process.env.ARENA_MCP_UPSTREAM ||= "http://127.0.0.1:8000";

const initialize = {
  jsonrpc: "2.0",
  id: 1,
  method: "initialize",
  params: {
    protocolVersion: "2025-03-26",
    capabilities: {},
    clientInfo: { name: "proxy-test", version: "1" },
  },
};

function request(path, authorization) {
  const headers = {
    "Content-Type": "application/json",
    Accept: "application/json, text/event-stream",
  };
  if (authorization) headers.Authorization = authorization;
  return new Request(`http://proxy.local${path}`, {
    method: "POST",
    headers,
    body: JSON.stringify(initialize),
  });
}

const health = await handler.fetch(new Request("http://proxy.local/healthz"));
assert.equal(health.status, 200);
assert.deepEqual(await health.json(), { ok: true, readOnly: true });

const unauthorized = await handler.fetch(request("/mcp"));
assert.equal(unauthorized.status, 401);

const authorized = await handler.fetch(request("/mcp", `Bearer ${token}`));
if (authorized.status !== 200) assert.fail(await authorized.text());
const initialized = await authorized.json();
assert.equal(initialized.result.serverInfo.name, "alphaevolve-studio-readonly");

const missing = await handler.fetch(new Request("http://proxy.local/not-allowed"));
assert.equal(missing.status, 404);

console.log("VERCEL_PROXY_LOCAL_REAL_UPSTREAM_TEST_PASS");
