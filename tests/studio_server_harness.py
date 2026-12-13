from __future__ import annotations

import json
import os
import re
import selectors
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SERVER_CLASS = "org.alphaevolve.studio.local.LocalStudioServer"


class StudioServerHarness:
    """Compiles the stdlib Java server and runs it on an ephemeral loopback port.

    Each test class gets an isolated temporary STUDIO_LEDGER_DB so live tests
    never create or mutate .studio/ in the working tree.
    """

    build_dir: tempfile.TemporaryDirectory
    client_build_dir: tempfile.TemporaryDirectory
    process_dir: tempfile.TemporaryDirectory
    ledger_dir: tempfile.TemporaryDirectory
    base_url: str

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.build_dir = tempfile.TemporaryDirectory(prefix="studio-api-classes-")
        cls.client_build_dir = tempfile.TemporaryDirectory(prefix="studio-java-client-")
        cls.process_dir = tempfile.TemporaryDirectory(prefix="studio-api-server-")
        cls.ledger_dir = tempfile.TemporaryDirectory(prefix="studio-api-ledger-")
        java_dir = ROOT / "local_studio/src/main/java/org/alphaevolve/studio/local"
        sources = [str(path) for path in sorted(java_dir.glob("*.java"))]
        compiled = subprocess.run(
            [
                shutil.which("javac"),
                "-encoding",
                "UTF-8",
                "--release",
                "11",
                "--add-modules",
                "jdk.httpserver",
                "-d",
                cls.build_dir.name,
                *sources,
            ],
            cwd=ROOT,
            text=True,
            capture_output=True,
            timeout=30,
            check=False,
        )
        if compiled.returncode != 0:
            raise RuntimeError(f"Java server compilation failed:\n{compiled.stderr}")
        client_dir = ROOT / "local_studio/clients/java/org/alphaevolve/studio/client"
        client_sources = [str(path) for path in sorted(client_dir.glob("*.java"))]
        client_compiled = subprocess.run(
            [
                shutil.which("javac"),
                "-encoding",
                "UTF-8",
                "--release",
                "11",
                "-d",
                cls.client_build_dir.name,
                *client_sources,
            ],
            cwd=ROOT,
            text=True,
            capture_output=True,
            timeout=30,
            check=False,
        )
        if client_compiled.returncode != 0:
            raise RuntimeError(f"Java client compilation failed:\n{client_compiled.stderr}")

        environment = os.environ.copy()
        environment["GEMINI_API_KEY"] = "test-secret-must-never-be-returned"
        environment["STUDIO_LEDGER_DB"] = str(Path(cls.ledger_dir.name) / "ledger.sqlite3")
        environment.pop("STUDIO_ALLOWED_HOSTS", None)
        # The readiness the server forwards must be the repository's own, not a
        # developer's upstream checkout or an evidence override.
        environment.pop("ALPHAEVOLVE_REPO", None)
        environment.pop("STUDIO_ADVERSARIAL_EVIDENCE", None)
        cls.process = subprocess.Popen(
            [
                shutil.which("java"),
                "--add-modules",
                "jdk.httpserver",
                "-cp",
                cls.build_dir.name,
                SERVER_CLASS,
                "--root",
                str(ROOT),
                "--webroot",
                str(ROOT / "local_studio/web"),
                "--host",
                "127.0.0.1",
                "--port",
                "0",
                "--python",
                sys.executable,
            ],
            cwd=ROOT,
            env=environment,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        selector = selectors.DefaultSelector()
        selector.register(cls.process.stdout, selectors.EVENT_READ)
        events = selector.select(timeout=10)
        selector.close()
        if not events:
            cls.process.kill()
            raise RuntimeError("Local Studio API did not start within 10 seconds.")
        line = cls.process.stdout.readline().strip()
        match = re.fullmatch(r"LISTENING http://127\.0\.0\.1:(\d+)", line)
        if not match:
            stderr = cls.process.stderr.read() if cls.process.stderr else ""
            cls.process.kill()
            raise RuntimeError(f"Unexpected Java server startup output {line!r}: {stderr}")
        cls.base_url = f"http://127.0.0.1:{match.group(1)}"

    @classmethod
    def tearDownClass(cls) -> None:
        process = getattr(cls, "process", None)
        if process is not None:
            process.terminate()
            try:
                process.communicate(timeout=5)  # reaps the process and closes its pipes
            except subprocess.TimeoutExpired:
                process.kill()
                process.communicate(timeout=5)
        for name in ("build_dir", "client_build_dir", "process_dir", "ledger_dir"):
            value = getattr(cls, name, None)
            if value is not None:
                value.cleanup()
        super().tearDownClass()

    @classmethod
    def launch_server(
        cls, extra_env: dict | None = None, keep_pipes: bool = False
    ) -> tuple[subprocess.Popen, str, int | None]:
        """Start a throwaway server with extra environment.

        Returns ``(process, stderr_text, port)``. A rejected configuration exits before printing
        anything, so ``port`` is ``None`` and ``stderr_text`` carries the refusal.


        Used to prove that a malformed security configuration fails closed instead of
        starting with a widened policy. The caller owns the process.
        """
        environment = os.environ.copy()
        environment["STUDIO_LEDGER_DB"] = str(Path(cls.ledger_dir.name) / "launch-ledger.sqlite3")
        environment.pop("STUDIO_ALLOWED_HOSTS", None)
        environment.pop("STUDIO_FRAME_ANCESTORS", None)
        environment.pop("ALPHAEVOLVE_REPO", None)
        environment.pop("STUDIO_ADVERSARIAL_EVIDENCE", None)
        for key, value in (extra_env or {}).items():
            environment[key] = value
        process = subprocess.Popen(
            [
                shutil.which("java"),
                "--add-modules",
                "jdk.httpserver",
                "-cp",
                cls.build_dir.name,
                SERVER_CLASS,
                "--root",
                str(ROOT),
                "--webroot",
                str(ROOT / "local_studio/web"),
                "--host",
                "127.0.0.1",
                "--port",
                "0",
                "--python",
                sys.executable,
            ],
            cwd=ROOT,
            env=environment,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        # A rejected configuration exits before printing; an accepted one keeps serving and
        # prints its LISTENING line. Read exactly one line so the caller can tell them apart.
        selector = selectors.DefaultSelector()
        selector.register(process.stdout, selectors.EVENT_READ)
        events = selector.select(timeout=10)
        selector.close()
        if not events:
            process.kill()
            process.wait(timeout=5)
            return process, (process.stderr.read() or ""), None
        line = process.stdout.readline().strip()
        if not line.startswith("LISTENING "):
            process.kill()
            process.wait(timeout=5)
            return process, (process.stderr.read() or ""), None
        port = int(line.rsplit(":", 1)[1])
        if not keep_pipes:
            # Detach the pipes: the caller owns the process and is expected to kill it.
            for stream in (process.stdout, process.stderr):
                if stream is not None:
                    stream.close()
        return process, "", port

    def request(self, method: str, path: str, payload=None, headers: dict | None = None, raw_body: bytes | None = None):
        request_headers = dict(headers or {})
        data = raw_body
        if payload is not None:
            request_headers.setdefault("Content-Type", "application/json")
            data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            self.base_url + path,
            data=data,
            headers=request_headers,
            method=method,
        )
        try:
            response = urllib.request.urlopen(req, timeout=25)
        except urllib.error.HTTPError as error:
            response = error
        body = response.read()
        return response.code, response.headers, body

    def get(self, path: str, headers: dict | None = None):
        return self.request("GET", path, headers=headers)

    def get_json(self, path: str, headers: dict | None = None):
        status, response_headers, body = self.get(path, headers=headers)
        return status, response_headers, json.loads(body)

    def post(self, path: str, payload: dict, headers: dict | None = None):
        return self.request("POST", path, payload=payload, headers=headers)

    def post_json(self, path: str, payload: dict, headers: dict | None = None):
        status, response_headers, body = self.post(path, payload, headers=headers)
        return status, response_headers, json.loads(body)

    def put_json(self, path: str, payload: dict, headers: dict | None = None):
        status, response_headers, body = self.request("PUT", path, payload=payload, headers=headers)
        return status, response_headers, json.loads(body)
