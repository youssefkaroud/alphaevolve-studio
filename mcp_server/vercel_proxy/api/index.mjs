// Dependency-free Vercel Web Standard function for the read-only Studio MCP server.
// ARENA_MCP_UPSTREAM must be the HTTPS origin of the Arena MCP server, without /mcp.

const FORWARD_REQUEST_HEADERS = [
  "authorization",
  "content-type",
  "accept",
  "mcp-session-id",
  "last-event-id",
  "mcp-protocol-version",
];

const HOP_BY_HOP_RESPONSE_HEADERS = new Set([
  "connection",
  "content-encoding",
  "content-length",
  "keep-alive",
  "proxy-authenticate",
  "proxy-authorization",
  "te",
  "trailer",
  "transfer-encoding",
  "upgrade",
]);

function upstreamOrigin() {
  const value = process.env.ARENA_MCP_UPSTREAM;
  if (!value) {
    throw new Error("ARENA_MCP_UPSTREAM is not configured");
  }
  const url = new URL(value);
  if (url.protocol !== "https:" && url.protocol !== "http:") {
    throw new Error("ARENA_MCP_UPSTREAM must use HTTP or HTTPS");
  }
  if (url.username || url.password || url.search || url.hash) {
    throw new Error("ARENA_MCP_UPSTREAM must not contain credentials, query, or fragment");
  }
  return url.origin;
}

function jsonError(status, error) {
  return Response.json({ error }, { status, headers: { "Cache-Control": "no-store" } });
}

export default {
  async fetch(request) {
    let upstream;
    try {
      upstream = upstreamOrigin();
    } catch {
      return jsonError(500, "proxy_configuration_error");
    }

    const incoming = new URL(request.url);
    const routeParameter = "__arena_path";
    const query = new URLSearchParams(incoming.search);
    let routePath = incoming.pathname;
    if (incoming.pathname === "/api/index") {
      routePath = query.get(routeParameter) || "";
    }
    query.delete(routeParameter);
    if (!["/", "/healthz", "/mcp"].includes(routePath)) {
      return jsonError(404, "not_found");
    }
    const search = query.toString();

    const headers = new Headers();
    for (const name of FORWARD_REQUEST_HEADERS) {
      const value = request.headers.get(name);
      if (value !== null) {
        headers.set(name, value);
      }
    }

    const method = request.method.toUpperCase();
    const body = method === "GET" || method === "HEAD" ? undefined : await request.arrayBuffer();
    let upstreamResponse;
    try {
      upstreamResponse = await fetch(new URL(routePath + (search ? `?${search}` : ""), upstream), {
        method,
        headers,
        body,
        redirect: "manual",
      });
    } catch {
      return jsonError(502, "upstream_unreachable");
    }

    const responseHeaders = new Headers();
    for (const [name, value] of upstreamResponse.headers) {
      if (!HOP_BY_HOP_RESPONSE_HEADERS.has(name.toLowerCase())) {
        responseHeaders.set(name, value);
      }
    }
    responseHeaders.set("Cache-Control", "no-store");
    return new Response(upstreamResponse.body, {
      status: upstreamResponse.status,
      statusText: upstreamResponse.statusText,
      headers: responseHeaders,
    });
  },
};
