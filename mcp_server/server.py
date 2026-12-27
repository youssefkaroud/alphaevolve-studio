"""Read-only Model Context Protocol server for this Studio checkout."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import uvicorn
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp

from . import files as file_store
from .auth import BearerAuthMiddleware

DEFAULT_ROOT = Path(__file__).resolve().parents[1]
READ_ONLY = ToolAnnotations(
    readOnlyHint=True,
    destructiveHint=False,
    idempotentHint=True,
    openWorldHint=False,
)


def _environment_list(name: str) -> list[str]:
    return [item.strip() for item in os.environ.get(name, "").split(",") if item.strip()]


def _environment_integer(name: str, default: int, minimum: int, maximum: int) -> int:
    raw = os.environ.get(name)
    if raw is None:
        return default
    try:
        value = int(raw)
    except ValueError as error:
        raise RuntimeError(f"{name} must be an integer") from error
    if not minimum <= value <= maximum:
        raise RuntimeError(f"{name} must be between {minimum} and {maximum}")
    return value


def _host() -> str:
    return os.environ.get("ARENA_MCP_HOST", "127.0.0.1")


def _port() -> int:
    return _environment_integer("ARENA_MCP_PORT", 8000, 1, 65535)


def _transport_security(host: str) -> TransportSecuritySettings | None:
    if host in {"127.0.0.1", "localhost", "::1"}:
        return None
    allowed_hosts = _environment_list("ARENA_MCP_ALLOWED_HOSTS")
    if not allowed_hosts:
        raise RuntimeError("ARENA_MCP_ALLOWED_HOSTS is required for a non-loopback host")
    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=allowed_hosts,
        allowed_origins=_environment_list("ARENA_MCP_ALLOWED_ORIGINS"),
    )


def create_server() -> FastMCP:
    """Create a new server with only read-only tools registered."""
    host = _host()
    root = Path(os.environ.get("ARENA_MCP_PROJECT_ROOT", str(DEFAULT_ROOT))).expanduser().resolve()
    if not root.is_dir():
        raise RuntimeError("ARENA_MCP_PROJECT_ROOT must name a directory")
    server = FastMCP(
        "alphaevolve-studio-readonly",
        instructions=(
            "Read-only inspection of one Studio project. No shell commands, edits, "
            "network requests, credential reads, or writes are available."
        ),
        host=host,
        port=_port(),
        streamable_http_path="/mcp",
        stateless_http=True,
        json_response=True,
        transport_security=_transport_security(host),
    )

    @server.tool(annotations=READ_ONLY)
    def get_status() -> dict[str, Any]:
        """Return the project name and the server's read-only capabilities."""
        return {
            "project": root.name or "project",
            "readOnly": True,
            "tools": ["list_files", "read_file", "search_files"],
        }

    @server.tool(annotations=READ_ONLY)
    def list_files(directory: str = "", max_entries: int = 200) -> dict[str, object]:
        """List safe relative file names, optionally below a project directory."""
        return file_store.list_files(root, directory, max_entries)

    @server.tool(annotations=READ_ONLY)
    def read_file(
        path: str,
        start_line: int = 1,
        end_line: int | None = None,
        max_bytes: int = 65536,
    ) -> dict[str, object]:
        """Read a bounded UTF-8 text range from a safe relative file path."""
        return file_store.read_file(root, path, start_line, end_line, max_bytes)

    @server.tool(annotations=READ_ONLY)
    def search_files(query: str, directory: str = "", max_results: int = 50) -> dict[str, object]:
        """Find a literal case-sensitive string in safe project text files."""
        return file_store.search_files(root, query, directory, max_results)

    @server.custom_route("/", methods=["GET"])
    async def index(_request: Request) -> JSONResponse:
        return JSONResponse(
            {
                "service": "alphaevolve-studio-readonly",
                "mcp": "/mcp",
                "readOnly": True,
            }
        )

    @server.custom_route("/healthz", methods=["GET"])
    async def health(_request: Request) -> JSONResponse:
        return JSONResponse({"ok": True, "readOnly": True})

    return server


def create_app() -> ASGIApp:
    """Wrap the MCP application with mandatory bearer authentication."""
    token = os.environ.get("ARENA_MCP_TOKEN")
    if not token:
        raise RuntimeError("ARENA_MCP_TOKEN must be set")
    return BearerAuthMiddleware(create_server().streamable_http_app(), token)


def main() -> None:
    """Run the authenticated Streamable HTTP server."""
    uvicorn.run(create_app(), host=_host(), port=_port(), log_level="info")


if __name__ == "__main__":
    main()
