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
import sys
import threading
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import studio_platform  # noqa: E402

#: The provider choices, and the environment variable each one is stored in.
#: These are the names ``run_secure.sh`` reads.
PROVIDERS = {
    "gemini": "GEMINI_API_KEY",
    "openai": "OPENAI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "generic-openai": "STUDIO_MODEL_API_KEY",
    "custom": "STUDIO_MODEL_API_KEY",
}
#: What each provider choice is called on the page.
PROVIDER_NAMES = {
    "gemini": "Gemini",
    "openai": "OpenAI",
    "anthropic": "Anthropic",
    "generic-openai": "OpenAI-compatible endpoint",
    "custom": "Custom model",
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


#: Every rule is scoped to the card, and every element sets its own colours.
#: The page is shown inside a preview pane whose text colour and background
#: are not the browser's defaults, so nothing here may depend on an inherited
#: colour, on ``color-scheme`` or on a rule for ``body``: the first version
#: did, and its labels were white on a white pane.
STYLE = """
#key-entry {
  color-scheme: light;
  box-sizing: border-box;
  width: 100%;
  max-width: 34rem;
  margin: 1.5rem auto;
  padding: 1.25rem 1.5rem 1.5rem;
  border: 1px solid #c4c9d1;
  border-radius: 12px;
  background-color: #ffffff;
  color: #16191d;
  font: 16px/1.5 system-ui, -apple-system, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
  text-align: left;
}
#key-entry *,
#key-entry *::before,
#key-entry *::after {
  box-sizing: border-box;
}
#key-entry h1 {
  margin: 0 0 0.5rem;
  font-size: 1.35rem;
  line-height: 1.25;
  font-weight: 700;
  color: #16191d;
}
#key-entry p {
  margin: 0.5rem 0;
  color: #16191d;
}
#key-entry code {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, "Liberation Mono", monospace;
  font-size: 0.9em;
  color: #16191d;
  background-color: #f1f3f5;
  padding: 0.05rem 0.3rem;
  border-radius: 4px;
  word-break: break-all;
}
#key-entry fieldset {
  min-width: 0;
  margin: 1.25rem 0 0;
  padding: 0.25rem 1rem 1rem;
  border: 1px solid #c4c9d1;
  border-radius: 8px;
}
#key-entry legend {
  padding: 0 0.4rem;
  font-weight: 700;
  color: #16191d;
}
#key-entry .hint {
  display: block;
  margin: 0.15rem 0 0.4rem;
  font-size: 0.875rem;
  line-height: 1.4;
  color: #4a515b;
}
#key-entry label {
  display: block;
  margin: 1.25rem 0 0;
  font-weight: 700;
  color: #16191d;
}
#key-entry .choice {
  display: flex;
  align-items: flex-start;
  gap: 0.6rem;
  margin: 0.5rem 0 0;
  padding: 0.55rem 0.65rem;
  border: 1px solid #c4c9d1;
  border-radius: 8px;
  font-weight: 400;
  color: #16191d;
  cursor: pointer;
}
#key-entry .choice span {
  color: inherit;
}
#key-entry .choice:hover {
  background-color: #f1f3f5;
}
#key-entry .choice input {
  flex: none;
  width: 1.15rem;
  height: 1.15rem;
  margin: 0.2rem 0 0;
  padding: 0;
  accent-color: #1d4ed8;
}
#key-entry .choice .where {
  display: block;
  font-size: 0.875rem;
  line-height: 1.4;
  color: #4a515b;
}
#key-entry input[type="text"],
#key-entry input[type="password"],
#key-entry button {
  display: block;
  width: 100%;
  margin: 0;
  padding: 0.6rem 0.7rem;
  font: inherit;
  line-height: 1.5;
  color: #16191d;
  background-color: #ffffff;
  border: 1px solid #7d8590;
  border-radius: 8px;
}
#key-entry input:focus,
#key-entry button:focus-visible {
  outline: 3px solid #2563eb;
  outline-offset: 1px;
  border-color: #2563eb;
}
#key-entry button {
  margin-top: 1.5rem;
  font-weight: 700;
  color: #ffffff;
  background-color: #1d4ed8;
  border-color: #1d4ed8;
  cursor: pointer;
}
#key-entry button:hover {
  background-color: #1e40af;
  border-color: #1e40af;
}
#key-entry .error {
  margin: 1rem 0;
  padding: 0.6rem 0.8rem;
  border: 1px solid #b42318;
  border-radius: 8px;
  background-color: #fef3f2;
  color: #7a271a;
}
#key-entry small {
  display: block;
  margin-top: 1rem;
  font-size: 0.875rem;
  line-height: 1.4;
  color: #4a515b;
}
"""


def _page(body: str) -> bytes:
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="referrer" content="no-referrer">
<title>API key entry</title>
<style>{STYLE}</style>
</head>
<body>
<main id="key-entry">
{body}
</main>
</body>
</html>
""".encode()


def form_page(state: State, error: str = "") -> bytes:
    choices = "".join(
        f'<label class="choice"><input type="radio" name="provider" value="{html.escape(provider)}" required>'
        f"<span>{html.escape(PROVIDER_NAMES[provider])}"
        f'<span class="where">stored as {html.escape(name)}</span></span></label>'
        for provider, name in PROVIDERS.items()
    )
    notice = f'<p class="error" role="alert">Not stored: {html.escape(error)}</p>' if error else ""
    return _page(
        "<h1>Enter an API key</h1>\n"
        "<p>The key is typed into a hidden field and stored in "
        f"<code>{html.escape(str(state.output))}</code>, a file only you can read, outside the "
        "repository. It is never shown again, never logged, and this page closes after the first "
        "key it accepts.</p>\n"
        f"{notice}\n"
        '<form method="post" action="/" autocomplete="off">\n'
        f'<input type="hidden" name="token" value="{html.escape(state.token)}">\n'
        "<fieldset>\n"
        "<legend>1. Provider</legend>\n"
        '<span class="hint">The service this key belongs to. It is stored under the variable shown.</span>\n'
        f"{choices}\n"
        "</fieldset>\n"
        '<label for="code">2. Entry code</label>\n'
        '<span class="hint" id="code-hint">The six digits given in the chat message beside this preview.</span>\n'
        '<input id="code" name="code" type="text" inputmode="numeric" pattern="[0-9]{6}" '
        'autocomplete="off" aria-describedby="code-hint" required>\n'
        '<label for="key">3. API key</label>\n'
        '<span class="hint" id="key-hint">Hidden while you type. It is stored once and never shown again.</span>\n'
        '<input id="key" name="key" type="password" autocomplete="off" spellcheck="false" '
        f'minlength="{MIN_KEY_LENGTH}" maxlength="{MAX_KEY_LENGTH}" aria-describedby="key-hint" required>\n'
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


def _print(line: str) -> None:
    """Log a line now: stdout is a pipe here, and a buffered log hides the requests."""
    print(line, flush=True)


class EntryServer(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address: tuple[str, int], state: State, log: Any = _print) -> None:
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
            if not self._matches(form, "token", state.token):
                # The form did not come from this page: a page that was replaced
                # when the server restarted, or a post from another site. It
                # stores nothing and costs no attempt, and the key is not echoed
                # back, so it has to be entered again on the reloaded page.
                self._send(
                    400, form_page(state, "This form is out of date. Reload the page, then enter the key again.")
                )
                return
            code = (form.get("code") or [""])[0].strip()
            if not (len(code) == len(state.code) and code.isdigit()):
                # A code of the wrong shape cannot be right, so it is not a guess.
                self._send(400, form_page(state, f"The entry code is {len(state.code)} digits."))
                return
            if not hmac.compare_digest(code.encode("utf-8"), state.code.encode("utf-8")):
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


def build_server(state: State, host: str, port: int, log: Any = _print) -> EntryServer:
    return EntryServer((host, port), state, log)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Serve the one-shot API key entry page.")
    parser.add_argument("--host", default="127.0.0.1", help="127.0.0.1 keeps the page to this machine")
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT), help="where the key is stored")
    parser.add_argument("--minutes", type=float, default=30.0, help="how long the page stays open")
    opening = parser.add_mutually_exclusive_group()
    opening.add_argument("--open", action="store_true", help="open the page even over SSH or without a display")
    opening.add_argument("--no-open", action="store_true", help="print the address without opening a browser")
    arguments = parser.parse_args(argv)

    state = State(
        code=f"{secrets.randbelow(1_000_000):06d}",
        token=secrets.token_urlsafe(32),
        output=Path(arguments.output).expanduser(),
    )
    server = build_server(state, arguments.host, arguments.port)
    host, port = str(server.server_address[0]), int(server.server_address[1])
    address = f"[{host}]" if ":" in host else host
    url = f"http://{address}:{port}/"
    # The page is served before anything is printed or opened, so a browser
    # that arrives at once finds it.
    serving = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.25}, daemon=True)
    serving.start()

    if host not in ("127.0.0.1", "::1", "localhost"):
        print(f"warning: the page is reachable from anything that can reach {host}:{port}.", flush=True)
    print(f"API key entry page: {url}", flush=True)
    print(f"Entry code: {state.code}", flush=True)
    print(f"The key will be stored in {state.output} (mode 0600).", flush=True)
    if studio_platform.on_windows_drive(state.output):
        print(
            "warning: that path is on a Windows drive mount, which keeps no file modes; "
            "the key file will not be private to you there.",
            flush=True,
        )
    wanted = "always" if arguments.open else "never" if arguments.no_open else "auto"
    opened = studio_platform.open_url(url) if studio_platform.should_open(wanted) else None
    if opened:
        print(f"The page was opened with {opened}.", flush=True)
    elif studio_platform.is_wsl():
        print("WSL: open that address in the Windows browser; WSL forwards localhost to it.", flush=True)
    elif wanted == "always":
        print("No browser could be started; open the address by hand.", flush=True)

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
