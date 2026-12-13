"""The hidden-input key page must store a key once, and never show or log it.

The page is the one place a person types a provider key into this workspace,
so what is tested here is what could go wrong with a secret: that it is not
echoed back, not written to a log, not stored where others can read it, and
that the page cannot be used a second time or by someone without the code.
"""

from __future__ import annotations

import importlib.util
import re
import stat
import subprocess
import sys
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]

_spec = importlib.util.spec_from_file_location("secret_entry_server", ROOT / "tools" / "secret_entry_server.py")
assert _spec and _spec.loader
page = importlib.util.module_from_spec(_spec)
# A dataclass looks itself up by module name while it is being defined.
sys.modules[_spec.name] = page
_spec.loader.exec_module(page)

KEY = "sk-test-0123456789abcdef"


class PageTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = TemporaryDirectory(prefix="secret-entry-")
        self.addCleanup(self.temp.cleanup)
        self.output = Path(self.temp.name) / "config" / "alphaevolve-studio" / "secrets.env"
        self.log: list[str] = []
        self.state = page.State(code="123456", token="token-abc", output=self.output)
        self.server = page.build_server(self.state, "127.0.0.1", 0, log=self.log.append)
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"

    def _stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def _request(self, path: str, data: bytes | None = None, method: str | None = None):
        request = urllib.request.Request(self.url + path, data=data, method=method)
        try:
            return urllib.request.urlopen(request, timeout=5)
        except urllib.error.HTTPError as error:
            return error

    def _get(self, path: str = "/") -> tuple[int, str]:
        with self._request(path) as response:
            return response.status, response.read().decode("utf-8")

    def _post(self, **fields: str) -> tuple[int, str]:
        data = urllib.parse.urlencode(fields).encode("utf-8")
        with self._request("/", data=data, method="POST") as response:
            return response.status, response.read().decode("utf-8")

    def _valid(self, **changes: str) -> dict[str, str]:
        return {"token": "token-abc", "code": "123456", "provider": "gemini", "key": KEY, **changes}

    def _wait_for(self, condition, what: str) -> None:
        """Wait for what the server does after it has sent a response.

        The handler writes the response first and only then logs the request
        and closes the page, so a client that holds the response has not
        necessarily got either yet.
        """
        deadline = time.monotonic() + 5
        while not condition() and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertTrue(condition(), f"the server did not {what} within five seconds")

    def test_the_page_asks_for_a_hidden_key(self) -> None:
        status, body = self._get()
        self.assertEqual(status, 200)
        self.assertIn('type="password"', body)
        self.assertIn('name="key"', body)
        self.assertIn('name="code"', body)
        self.assertIn('value="token-abc"', body)
        self.assertEqual(body.count('type="radio" name="provider"'), len(page.PROVIDERS))
        for provider, name in page.PROVIDERS.items():
            self.assertIn(f'value="{provider}"', body)
            self.assertIn(page.PROVIDER_NAMES[provider], body)
            self.assertIn(f"stored as {name}", body)
        # Every field is named, in order, and says what belongs in it.
        for label in ("1. Provider", "2. Entry code", "3. API key", "Store the key"):
            self.assertIn(label, body)
        self.assertIn("The six digits given in the chat message", body)
        self.assertIn("Hidden while you type", body)
        with self._request("/") as response:
            self.assertEqual(response.headers["Cache-Control"], "no-store")
            self.assertEqual(response.headers["Referrer-Policy"], "no-referrer")
            self.assertEqual(response.headers["X-Content-Type-Options"], "nosniff")

    def test_every_label_and_hint_points_at_a_field(self) -> None:
        _, body = self._get()
        ids = set(re.findall(r'id="([^"]+)"', body))
        targets = re.findall(r'<label for="([^"]+)"', body) + re.findall(r'aria-describedby="([^"]+)"', body)
        self.assertEqual(sorted(targets), ["code", "code-hint", "key", "key-hint"])
        for target in targets:
            self.assertIn(target, ids)

    def test_the_page_sets_its_own_colours_and_scopes_every_rule(self) -> None:
        """A preview pane supplies its own text colour and background.

        The first version of the page inherited both, and its labels were
        white on white. Every rule is therefore scoped to the card, and every
        element that carries text sets a colour of its own.
        """
        _, body = self._get()
        css = body.split("<style>", 1)[1].split("</style>", 1)[0]
        self.assertNotIn("light dark", css)
        self.assertNotIn("prefers-color-scheme", css)
        rules: dict[str, str] = {}
        blocks = [block for block in css.split("}") if block.strip()]
        self.assertGreater(len(blocks), 10)
        for block in blocks:
            selectors, _, declarations = block.partition("{")
            self.assertTrue(declarations.strip(), block)
            for selector in selectors.split(","):
                selector = selector.strip()
                self.assertTrue(selector.startswith("#key-entry"), selector)
                rules[selector] = declarations
        card = rules["#key-entry"]
        for declaration in ("background-color: #ffffff", "color: #16191d", "color-scheme: light"):
            self.assertIn(declaration, card)
        for selector in (
            "#key-entry h1",
            "#key-entry p",
            "#key-entry code",
            "#key-entry legend",
            "#key-entry .hint",
            "#key-entry label",
            "#key-entry .choice",
            "#key-entry .choice span",
            "#key-entry .choice .where",
            '#key-entry input[type="text"]',
            '#key-entry input[type="password"]',
            "#key-entry button",
            "#key-entry .error",
            "#key-entry small",
        ):
            self.assertIn("color:", rules[selector], selector)

    def test_nothing_but_the_page_is_served(self) -> None:
        self.assertEqual(self._get("/favicon.ico")[0], 204)
        self.assertEqual(self._get("/shell")[0], 404)
        # A POST to any other path is refused before the form is even read.
        with self._request("/shell", data=b"token=x", method="POST") as response:
            self.assertEqual(response.status, 404)
        for path, status in (("/", 200), ("/favicon.ico", 204), ("/shell", 404)):
            with self._request(path, method="HEAD") as response:
                self.assertEqual(response.status, status, path)
                self.assertEqual(response.read(), b"")
        self.assertFalse(self.state.done.is_set())

    def test_a_wrong_code_is_refused_and_counted(self) -> None:
        for code in ("000000", "999999", "123457"):
            with self.subTest(code=code):
                status, body = self._post(**self._valid(code=code))
                self.assertEqual(status, 400)
                self.assertIn("Not stored: The entry code was not right.", body)
                self.assertNotIn(KEY, body)
        self.assertEqual(self.state.attempts_left, page.MAX_ATTEMPTS - 3)
        self.assertFalse(self.output.exists())
        self.assertFalse(self.state.done.is_set())

    def test_a_stale_form_or_a_malformed_code_costs_no_attempt(self) -> None:
        for fields, message in (
            ({"token": "wrong"}, "This form is out of date."),
            ({"token": ""}, "This form is out of date."),
            ({"code": "12345"}, "The entry code is 6 digits."),
            ({"code": "abcdef"}, "The entry code is 6 digits."),
            ({"code": ""}, "The entry code is 6 digits."),
            ({"code": "1234567"}, "The entry code is 6 digits."),
        ):
            with self.subTest(fields=fields):
                status, body = self._post(**self._valid(**fields))
                self.assertEqual(status, 400)
                self.assertIn(message, body)
                self.assertNotIn(KEY, body)
        self.assertEqual(self.state.attempts_left, page.MAX_ATTEMPTS)
        self.assertFalse(self.output.exists())
        self.assertFalse(self.state.done.is_set())

    def test_too_many_wrong_codes_close_the_page(self) -> None:
        for _ in range(page.MAX_ATTEMPTS - 1):
            self.assertEqual(self._post(**self._valid(code="000000"))[0], 400)
        status, body = self._post(**self._valid(code="000000"))
        self.assertEqual(status, 429)
        self.assertIn("Page closed", body)
        self._wait_for(self.state.done.is_set, "close the page after too many wrong codes")
        # Not even the right code is accepted afterwards.
        self.assertEqual(self._post(**self._valid())[0], 409)
        self.assertIn("Page closed", self._get()[1])
        self.assertFalse(self.output.exists())

    def test_an_unusable_key_is_refused_without_costing_an_attempt(self) -> None:
        for provider, key, message in (
            ("gemini", "short", "at least 8"),
            ("gemini", "has a space inside", "spaces or control characters"),
            ("gemini", "tab\tinside", "spaces or control characters"),
            ("gemini", "x" * (page.MAX_KEY_LENGTH + 1), "at most 512"),
            ("gemini", "", "at least 8"),
            ("nope", KEY, "Choose a provider."),
        ):
            with self.subTest(provider=provider, key=key[:12]):
                status, body = self._post(**self._valid(provider=provider, key=key))
                self.assertEqual(status, 400)
                self.assertIn(message, body)
        self.assertEqual(self.state.attempts_left, page.MAX_ATTEMPTS)
        self.assertFalse(self.output.exists())
        self.assertFalse(self.state.done.is_set())

    def test_the_first_valid_key_is_stored_once(self) -> None:
        status, body = self._post(**self._valid())
        self.assertEqual(status, 200)
        self.assertIn("GEMINI_API_KEY", body)
        self.assertIn("Key stored", body)
        self.assertNotIn(KEY, body)
        self.assertEqual(self.output.read_text(encoding="utf-8"), f"export GEMINI_API_KEY='{KEY}'\n")
        self.assertEqual(stat.S_IMODE(self.output.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.output.parent.stat().st_mode), 0o700)
        self.assertEqual(self.state.stored, "GEMINI_API_KEY")
        self._wait_for(self.state.done.is_set, "close the page after storing the key")
        # A second key does not replace the first, and the page says it is closed.
        status, body = self._post(**self._valid(provider="openai", key="sk-second-key-value"))
        self.assertEqual(status, 409)
        self.assertNotIn("sk-second-key-value", body)
        self.assertEqual(self.output.read_text(encoding="utf-8"), f"export GEMINI_API_KEY='{KEY}'\n")
        self.assertIn("already stored", self._get()[1])

    def test_the_key_is_never_logged(self) -> None:
        self.assertEqual(self._get()[0], 200)
        self.assertEqual(self._post(**self._valid())[0], 200)
        self._wait_for(lambda: len(self.log) >= 2, "log the two requests")
        self.assertEqual(self.log, ["GET / 200", "POST / 200"])
        self.assertNotIn(KEY, "\n".join(self.log))
        # A key pasted into the address by mistake is not logged either, and
        # the line for that request is written before it is checked.
        self._get(f"/?leaked={KEY}")
        self._wait_for(lambda: len(self.log) >= 3, "log the third request")
        self.assertEqual(self.log[2], "GET / 200")
        self.assertNotIn(KEY, "\n".join(self.log))

    def test_the_file_keeps_other_lines_and_replaces_an_earlier_key(self) -> None:
        self.output.parent.mkdir(parents=True)
        self.output.write_text(
            "export OPENAI_API_KEY='kept'\n# a note\nexport GEMINI_API_KEY='old'\n", encoding="utf-8"
        )
        self.assertEqual(self._post(**self._valid())[0], 200)
        self.assertEqual(
            self.output.read_text(encoding="utf-8"),
            f"export OPENAI_API_KEY='kept'\n# a note\nexport GEMINI_API_KEY='{KEY}'\n",
        )
        self.assertEqual([path.name for path in self.output.parent.iterdir()], ["secrets.env"])

    def test_a_key_with_a_quote_survives_the_shell(self) -> None:
        awkward = "ab'cd\"ef$gh`ij"
        self.assertEqual(self._post(**self._valid(provider="generic-openai", key=awkward))[0], 200)
        completed = subprocess.run(
            ["bash", "-c", '. "$1"; printf %s "$STUDIO_MODEL_API_KEY"', "_", str(self.output)],
            text=True,
            capture_output=True,
            timeout=10,
            check=True,
        )
        self.assertEqual(completed.stdout, awkward)

    def test_surrounding_whitespace_is_not_stored(self) -> None:
        self.assertEqual(self._post(**self._valid(key=f"  {KEY}\n"))[0], 200)
        self.assertEqual(self.output.read_text(encoding="utf-8"), f"export GEMINI_API_KEY='{KEY}'\n")


if __name__ == "__main__":
    unittest.main()
