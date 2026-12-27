from __future__ import annotations

import asyncio

from mcp_server.server import create_server


def test_only_read_only_tools_are_registered() -> None:
    server = create_server()
    tools = asyncio.run(server.list_tools())
    assert {tool.name for tool in tools} == {"get_status", "list_files", "read_file", "search_files"}
    assert all(tool.annotations and tool.annotations.readOnlyHint for tool in tools)
    assert all(tool.annotations and not tool.annotations.openWorldHint for tool in tools)
