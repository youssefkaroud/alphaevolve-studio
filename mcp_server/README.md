# Read-only Studio MCP server

This package exposes a small, read-only MCP server for the current Studio checkout. It is intended for the **Freebuff → Arena** direction: Freebuff calls this server through its Custom MCP integration.

## Tools

- `get_status`: project name and read-only capability information.
- `list_files`: safe relative file names, optionally below a directory.
- `read_file`: bounded UTF-8 text ranges from safe files.
- `search_files`: literal, case-sensitive search in safe text files.

There are deliberately no shell, edit, delete, network, or credential tools. Absolute paths, traversal, symlinks, sensitive files, and files larger than 1 MiB are refused. Binary and non-UTF-8 content cannot be read. Returned paths are relative to the selected project.

## Run locally

Use an isolated environment and a random token; do not commit the token.

```bash
python3 -m venv /tmp/alphaevolve-mcp-venv
/tmp/alphaevolve-mcp-venv/bin/pip install -r mcp_server/requirements.txt
export ARENA_MCP_TOKEN='replace-with-a-long-random-token'
export ARENA_MCP_PROJECT_ROOT="$PWD"
/tmp/alphaevolve-mcp-venv/bin/python -m mcp_server
```

The default listener is `127.0.0.1:8000`, with MCP at `/mcp` and health at `/healthz`. Put a trusted HTTPS reverse proxy in front before giving Freebuff a remote URL. The proxy must preserve the `/mcp` path and the `Authorization` header.

## Remote settings

- `ARENA_MCP_HOST`: default `127.0.0.1`; use `0.0.0.0` only with an explicit host allowlist.
- `ARENA_MCP_PORT`: default `8000`.
- `ARENA_MCP_PROJECT_ROOT`: defaults to this repository; set it to the one project you intend to share.
- `ARENA_MCP_TOKEN`: required static bearer token.
- `ARENA_MCP_ALLOWED_HOSTS`: comma-separated Host values required for a non-loopback listener.
- `ARENA_MCP_ALLOWED_ORIGINS`: comma-separated Origin values allowed for a non-loopback listener; server-to-server clients may omit Origin.

For example, a non-loopback deployment must explicitly allow its public host and any browser origins it uses. HTTPS termination and token storage remain the deployment operator's responsibility.

## Tests

The tests are isolated from the main suite so the main project does not need the MCP SDK installed:

```bash
python3 -m pytest -q mcp_server/tests
```

Run them with the isolated SDK and the repository's normal pytest dependencies on `PYTHONPATH`.
