#!/usr/bin/env python3
"""A one-shot, hidden-input page for entering an API key.

The key is typed into a password field, posted once, and written to a file
that only the current user can read, outside the repository. The page never
shows the key again, the server never logs it, and the server stops after the
first key it accepts, after too many wrong entry codes, or when its time is up.

Nothing here runs a shell or serves anything but this page. The entry code is
printed at start-up and is meant to be told to the person who will type the
key, so that someone who only knows the address cannot use the page first.

    python3 tools/secret_entry_server.py --host 127.0.0.1 --port 8766

To use the stored key in a shell:

    source ~/.config/alphaevolve-studio/secrets.env
"""

from __future__ import annotations

import argparse
import dataclasses
import hmac
import html
import http.server
import os
import secrets
import threading
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

#: The provider choices, and the environment variable each one is stored in.
#: These are the names ``run_secure.sh`` reads.
PROVIDERS = {
    "gemini": "GEMINI_API_KEY",
    "openai": "OPENAI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "generic-openai": "STUDIO_MODEL_API_KEY",
    "custom": "STUDIO_MODEL_API_KEY",
}
DEFAULT_OUTPUT = Path("~/.config/alphaevolve-studio/secrets.env")
MIN_KEY_LENGTH = 8
MAX_KEY_LENGTH = 512
MAX_BODY = 8192
MAX_ATTEMPTS = 5


@dataclasses.dataclass
class State:
    """What one run of the page knows, shared by its request handlers."""

    code: str
    token: str
    output: Path
    attempts_left: int = MAX_ATTEMPTS
    #: The variable name a key was stored under, or an empty string.
    stored: str = ""
    #: True once too many wrong entry codes closed the page.
    closed: bool = False
    done: threading.Event = dataclasses.field(default_factory=threading.Event)
    lock: threading.Lock = dataclasses.field(default_factory=threading.Lock)


def validate(provider: str, raw: str) -> tuple[str, str]:
    """Return the variable name and the key to store, or raise ``ValueError``."""
    name = PROVIDERS.get(provider)
    if name is None:
        raise ValueError("Choose a provider.")
    key = raw.strip()
    if len(key) < MIN_KEY_LENGTH:
        raise ValueError(f"The key must be at least {MIN_KEY_LENGTH} characters.")
    if len(key) > MAX_KEY_LENGTH:
        raise ValueError(f"The key must be at most {MAX_KEY_LENGTH} characters.")
    if any(character.isspace() or ord(character) < 32 or ord(character) == 127 for character in key):
        raise ValueError("The key must not contain spaces or control characters.")
    return name, key


def store_key(path: Path, name: str, value: str) -> None:
    """Write ``export NAME='value'`` to ``path``, replacing any earlier line for it.

    The file is created with mode 0600 in a directory with mode 0700, and is
    replaced atomically, so a reader never sees a half-written key.
    """
    path = path.expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.parent.chmod(0o700)
    prefix = f"export {name}="
    kept: list[str] = []
    if path.exists():
        kept = [line for line in path.read_text(encoding="utf-8").splitlines() if not line.startswith(prefix)]
    quoted = "'" + value.replace("'", "'\\''") + "'"
    content = "".join(f"{line}\n" for line in [*kept, prefix + quoted])
    temporary = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(content)
    os.replace(temporary, path)
    path.chmod(0o600)


def _page(body: str) -> bytes:
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="referrer" content="no-referrer">
<title>API key entry</title>
<style>
  :root {{ color-scheme: light dark; }}
  body {{ font: 16px/1.5 system-ui, sans-serif; margin: 0; display: grid; place-items: center; min-height: 100vh; }}
  main {{ width: min(34rem, 92vw); padding: 1.5rem; border: 1px solid #8884; border-radius: 12px; }}
  h1 {{ font-size: 1.3rem; margin-top: 0; }}
  label {{ display: block; margin-top: 1rem; font-weight: 600; }}
  input, select, button {{ width: 100%; box-sizing: border-box; margin-top: .35rem; padding: .6rem;
    font: inherit; border-radius: 8px; border: 1px solid #8886; background: transparent; color: inherit; }}
  button {{ margin-top: 1.5rem; font-weight: 600; cursor: pointer; }}
  .error {{ padding: .6rem .8rem; border: 1px solid #c0392b; border-radius: 8px; }}
  small {{ display: block; margin-top: 1rem; opacity: .8; }}
  code {{ word-break: break-all; }}
</style>
</head>
<body>
<main>
{body}
</main>
</body>
</html>
""".encode()


def form_page(state: State, error: str = "") -> bytes:
    options = "".join(
        f'<option value="{html.escape(provider)}">{html.escape(provider)} ({html.escape(name)})</option>'
        for provider, name in PROVIDERS.items()
    )
    notice = f'<p class="error" role="alert">{html.escape(error)}</p>' if error else ""
    return _page(
        "<h1>Enter an API key</h1>\n"
        "<p>The key is typed into a hidden field and stored in "
        f"<code>{html.escape(str(state.output))}</code>, readable only by you and outside the "
        "repository. It is never shown again, never logged, and this page closes after the first "
        "key it accepts.</p>\n"
        f"{notice}\n"
        '<form method="post" action="/" autocomplete="off">\n'
        f'<input type="hidden" name="token" value="{html.escape(state.token)}">\n'
        '<label for="provider">Provider</label>\n'
        f'<select id="provider" name="provider">{options}</select>\n'
        '<label for="code">Entry code</label>\n'
        '<input id="code" name="code" inputmode="numeric" autocomplete="off" required>\n'
        '<label for="key">API key</label>\n'
        '<input id="key" name="key" type="password" autocomplete="off" spellcheck="false" '
        f'minlength="{MIN_KEY_LENGTH}" maxlength="{MAX_KEY_LENGTH}" required autofocus>\n'
        '<button type="submit">Store the key</button>\n'
        "</form>\n"
        "<small>Load it in a shell with "
        f"<code>source {html.escape(str(state.output))}</code>. The local workbench never receives it.</small>"
    )


def stored_page(name: str) -> bytes:
    return _page(
        "<h1>Key stored</h1>\n"
        f"<p><code>{html.escape(name)}</code> was written to the file. It is not shown here and "
        "will not be shown again.</p>\n"
        "<p>This page is closed.</p>"
    )


def closed_page(message: str) -> bytes:
    return _page(f"<h1>Page closed</h1>\n<p>{html.escape(message)}</p>")


class EntryServer(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address: tuple[str, int], state: State, log: Any = print) -> None:
        super().__init__(address, EntryHandler)
        self.state = state
        self.log = log


class EntryHandler(http.server.BaseHTTPRequestHandler):
    server: EntryServer

    def _send(self, status: int, body: bytes, content_type: str = "text/html; charset=utf-8") -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)
        # The path is logged without its query string, so that a key that was
        # pasted into the address by mistake is not written to the log either.
        self.server.log(f"{self.command} {urlsplit(self.path).path} {status}")

    def log_message(self, format: str, *args: Any) -> None:
        """The default logging is off: it would print the request line."""

    def do_GET(self) -> None:
        path = urlsplit(self.path).path
        if path == "/":
            if self.server.state.stored:
                self._send(200, closed_page("A key was already stored."))
            elif self.server.state.closed:
                self._send(200, closed_page("This page was closed after too many wrong entry codes."))
            else:
                self._send(200, form_page(self.server.state))
        elif path == "/favicon.ico":
            self._send(204, b"", "image/x-icon")
        else:
            self._send(404, b"Not found\n", "text/plain; charset=utf-8")

    def do_HEAD(self) -> None:
        path = urlsplit(self.path).path
        if path == "/":
            self._send(200, b"")
        elif path == "/favicon.ico":
            self._send(204, b"", "image/x-icon")
        else:
            self._send(404, b"", "text/plain; charset=utf-8")

    def _matches(self, form: dict[str, list[str]], field: str, expected: str) -> bool:
        given = (form.get(field) or [""])[0]
        return hmac.compare_digest(given.encode("utf-8"), expected.encode("utf-8"))

    def do_POST(self) -> None:
        state = self.server.state
        if urlsplit(self.path).path != "/":
            self._send(404, b"Not found\n", "text/plain; charset=utf-8")
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0 or length > MAX_BODY:
            self._send(400, form_page(state, "The form was not sent correctly."))
            return
        form = parse_qs(self.rfile.read(length).decode("utf-8", "replace"), keep_blank_values=True)

        with state.lock:
            if state.stored:
                self._send(409, closed_page("A key was already stored."))
                return
            if state.closed:
                self._send(409, closed_page("This page was closed after too many wrong entry codes."))
                return
            if not self._matches(form, "token", state.token) or not self._matches(form, "code", state.code):
                state.attempts_left -= 1
                if state.attempts_left <= 0:
                    state.closed = True
                    self._send(429, closed_page("Too many wrong entry codes. This page is closed."))
                    state.done.set()
                else:
                    self._send(400, form_page(state, "The entry code was not right."))
                return
            try:
                name, key = validate((form.get("provider") or [""])[0], (form.get("key") or [""])[0])
            except ValueError as error:
                self._send(400, form_page(state, str(error)))
                return
            store_key(state.output, name, key)
            state.stored = name
        self._send(200, stored_page(name))
        state.done.set()


def build_server(state: State, host: str, port: int, log: Any = print) -> EntryServer:
    return EntryServer((host, port), state, log)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Serve the one-shot API key entry page.")
    parser.add_argument("--host", default="127.0.0.1", help="127.0.0.1 keeps the page to this machine")
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT), help="where the key is stored")
    parser.add_argument("--minutes", type=float, default=30.0, help="how long the page stays open")
    arguments = parser.parse_args(argv)

    state = State(
        code=f"{secrets.randbelow(1_000_000):06d}",
        token=secrets.token_urlsafe(32),
        output=Path(arguments.output).expanduser(),
    )
    server = build_server(state, arguments.host, arguments.port)
    host, port = str(server.server_address[0]), int(server.server_address[1])
    if host not in ("127.0.0.1", "::1", "localhost"):
        print(f"warning: the page is reachable from anything that can reach {host}:{port}.", flush=True)
    print(f"API key entry page: http://{host}:{port}/", flush=True)
    print(f"Entry code: {state.code}", flush=True)
    print(f"The key will be stored in {state.output} (mode 0600).", flush=True)

    serving = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.25}, daemon=True)
    serving.start()
    finished = state.done.wait(timeout=max(arguments.minutes, 0.0) * 60.0)
    server.shutdown()
    server.server_close()
    if state.stored:
        print(f"stored {state.stored}; the page is closed.", flush=True)
    elif finished:
        print("the page was closed after too many wrong entry codes.", flush=True)
    else:
        print("the time is up; the page is closed and no key was stored.", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
