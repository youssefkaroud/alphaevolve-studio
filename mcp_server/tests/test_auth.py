from __future__ import annotations

import asyncio

import httpx
from starlette.responses import JSONResponse
from starlette.types import Receive, Scope, Send

from mcp_server.auth import BearerAuthMiddleware


async def _ok(scope: Scope, receive: Receive, send: Send) -> None:
    await JSONResponse({"ok": True})(scope, receive, send)


def _get(app: BearerAuthMiddleware, path: str = "/mcp", token: str | None = None) -> int:
    async def run() -> int:
        headers = {"Authorization": f"Bearer {token}"} if token is not None else {}
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            response = await client.get(path, headers=headers)
            return response.status_code

    return asyncio.run(run())


def test_bearer_auth_and_health_exemption() -> None:
    app = BearerAuthMiddleware(_ok, "correct-token")
    assert _get(app) == 401
    assert _get(app, token="wrong-token") == 401
    assert _get(app, token="correct-token") == 200
    assert _get(app, path="/healthz") == 200
