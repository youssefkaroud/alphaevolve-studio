"""Bearer authentication for the read-only MCP HTTP application."""

from __future__ import annotations

import hmac

from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send


class BearerAuthMiddleware:
    """Require a static bearer token except for the minimal health endpoint."""

    def __init__(self, app: ASGIApp, token: str) -> None:
        if not token:
            raise ValueError("A bearer token is required")
        self.app = app
        self._token = token.encode("utf-8")

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope.get("path") in {"/", "/healthz"}:
            await self.app(scope, receive, send)
            return
        authorization = Headers(scope=scope).get("authorization", "")
        scheme, separator, supplied = authorization.partition(" ")
        valid = (
            bool(separator)
            and scheme.lower() == "bearer"
            and hmac.compare_digest(supplied.encode("utf-8"), self._token)
        )
        if not valid:
            response = JSONResponse(
                {"error": "unauthorized"},
                status_code=401,
                headers={"WWW-Authenticate": "Bearer", "Cache-Control": "no-store"},
            )
            await response(scope, receive, send)
            return
        await self.app(scope, receive, send)
