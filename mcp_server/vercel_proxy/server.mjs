import http from "node:http";

import handler from "./api/index.mjs";

const port = Number(process.env.PORT || 3000);
const hopByHopResponseHeaders = new Set([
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

function error(response, status, message) {
  response.writeHead(status, {
    "Content-Type": "application/json",
    "Cache-Control": "no-store",
  });
  response.end(JSON.stringify({ error: message }));
}

const server = http.createServer(async (request, response) => {
  try {
    const method = request.method || "GET";
    const url = new URL(request.url || "/", `http://${request.headers.host || "localhost"}`);
    const headers = new Headers();
    for (const [name, value] of Object.entries(request.headers)) {
      if (typeof value === "string") headers.set(name, value);
      else if (Array.isArray(value)) {
        for (const item of value) headers.append(name, item);
      }
    }

    const chunks = [];
    if (method !== "GET" && method !== "HEAD") {
      for await (const chunk of request) chunks.push(chunk);
    }
    const body = chunks.length ? Buffer.concat(chunks) : undefined;
    const webRequest = new Request(url, { method, headers, body });
    const upstreamResponse = await handler.fetch(webRequest);
    const responseHeaders = {};
    upstreamResponse.headers.forEach((value, name) => {
      if (!hopByHopResponseHeaders.has(name.toLowerCase())) {
        responseHeaders[name] = value;
      }
    });
    responseHeaders["cache-control"] = "no-store";
    response.writeHead(upstreamResponse.status, responseHeaders);
    if (upstreamResponse.body) {
      for await (const chunk of upstreamResponse.body) response.write(chunk);
    }
    response.end();
  } catch {
    if (!response.headersSent) error(response, 500, "proxy_error");
    else response.destroy();
  }
});

server.listen(port);
