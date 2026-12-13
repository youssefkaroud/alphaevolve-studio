from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tests.studio_server_harness import StudioServerHarness  # noqa: E402


@unittest.skipUnless(shutil.which("javac") and shutil.which("java"), "A JDK is required for local REST API tests")
class LocalStudioApiTests(StudioServerHarness, unittest.TestCase):
    def test_homepage_and_security_headers_are_local(self) -> None:
        status, headers, body = self.get("/")
        self.assertEqual(status, 200)
        self.assertIn(b"Make better code", body)
        self.assertEqual(headers.get("X-Content-Type-Options"), "nosniff")
        csp = headers.get("Content-Security-Policy", "")
        self.assertIn("connect-src 'self'", csp)
        # Default posture: the unauthenticated local service may not be framed by anyone.
        self.assertIn("frame-ancestors 'none'", csp)
        self.assertEqual(headers.get("X-Frame-Options"), "DENY")

    def test_frame_ancestors_env_is_exact_origin_or_subdomain_only(self) -> None:
        # A trusted preview may name exact origins or a subdomain pattern; anything wider or
        # malformed must refuse to start rather than widen the policy.
        for rejected in (
            "*",
            "https://*",
            "https://*.com",
            "'none'",
            "'self'",
            "http://",
            "http://evil.example.com/path",
            "https://ok.example.com; script-src *",
        ):
            process, stderr, port = self.launch_server({"STUDIO_FRAME_ANCESTORS": rejected})
            self.assertIsNone(port, rejected)
            self.assertNotEqual(process.returncode, 0, f"{rejected!r} must not start a server")
            self.assertIn("STUDIO_FRAME_ANCESTORS", stderr, rejected)
        # Exact origins and CSP subdomain patterns are accepted.
        for accepted in ("https://8765-abc123.e2b.app", "https://*.e2b.app"):
            process, stderr, port = self.launch_server({"STUDIO_FRAME_ANCESTORS": accepted})
            self.assertIsNone(process.poll(), f"{accepted!r} should start: {stderr}")
            self.assertIsNotNone(port, accepted)
            process.kill()
            process.wait(timeout=5)

    def test_preview_host_serves_page_and_assets_but_still_refuses_cross_site(self) -> None:
        """The exact configuration a trusted preview proxy uses must actually work end to end.

        This is the regression that broke the last preview: the bind and Host/Origin allowlists
        were widened, but framing was still DENY, so an embedding preview refused the page. Here
        one server started with the preview configuration must serve the page, its assets, and a
        bridge route to a proxied Host/Origin, must be embed-able, and must still refuse
        cross-site browser requests.
        """
        process, stderr, port = self.launch_server(
            {
                "STUDIO_ALLOWED_HOSTS": "*.e2b.app,e2b.app",
                "STUDIO_FRAME_ANCESTORS": "https://*.e2b.app",
            },
            keep_pipes=True,
        )
        try:
            self.assertIsNone(process.poll(), f"preview configuration should start: {stderr}")
            self.assertIsNotNone(port, stderr)
            base = f"http://127.0.0.1:{port}"
            preview_host = f"{port}-abc123.e2b.app"
            proxy_headers = {
                "Host": preview_host,
                "Origin": f"https://{preview_host}",
                "Sec-Fetch-Mode": "navigate",
                "Sec-Fetch-Dest": "iframe",
                "Sec-Fetch-Site": "same-origin",
            }

            def fetch(path: str, headers: dict):
                request = urllib.request.Request(base + path, headers=headers)
                try:
                    response = urllib.request.urlopen(request, timeout=25)
                except urllib.error.HTTPError as error:
                    return error.code, error.headers, error.read()
                return response.code, response.headers, response.read()

            for path, marker in (
                ("/", b'id="gate-note"'),
                ("/assets/studio.css", b""),
                ("/assets/studio.js", b""),
                ("/api/v1/status", b"apiKeyAcceptedByRestApi"),
                ("/api/v1/catalog", b"interval_scheduling_qaoa"),
            ):
                status, headers, body = fetch(path, proxy_headers)
                self.assertEqual(status, 200, f"{path} via preview Host")
                self.assertIn(marker, body, path)
                self.assertIsNone(headers.get("X-Frame-Options"), f"{path} sends X-Frame-Options")
                self.assertIn(
                    "frame-ancestors 'self' https://*.e2b.app",
                    headers.get("Content-Security-Policy", ""),
                    path,
                )

            status, _headers, body = fetch(
                "/api/v1/status", {"Host": preview_host, "Sec-Fetch-Site": "cross-site"}
            )
            self.assertEqual(status, 403)
            self.assertIn(b"Cross-site", body)
        finally:
            process.kill()
            for stream in (process.stdout, process.stderr):
                if stream is not None and not stream.closed:
                    stream.close()
            process.wait(timeout=5)

    def test_status_and_readiness_expose_no_key_and_stay_gated(self) -> None:
        status, _headers, body = self.get("/api/v1/status")
        self.assertEqual(status, 200)
        status_json = json.loads(body)
        self.assertFalse(status_json["apiKeyAcceptedByRestApi"])
        self.assertNotIn(b"test-secret-must-never-be-returned", body)

        status, _headers, body = self.get("/api/v1/readiness")
        self.assertEqual(status, 200)
        readiness = json.loads(body)
        self.assertFalse(readiness["executionAllowed"])
        gates = {item["id"]: item for item in readiness["gates"]}
        # Trusted scoring and adversarial isolation are approved. The server
        # this test starts has no separate AlphaEvolve checkout, and that is
        # what keeps executionAllowed false.
        self.assertTrue(gates["trusted-scoring"]["passed"])
        self.assertTrue(gates["isolation-integration"]["passed"])
        self.assertEqual(gates["official-runner"]["status"], "not-configured")

    def test_request_preview_uses_same_local_conservative_compactor(self) -> None:
        payload = {
            "objective": "Improve median latency.",
            "taskContract": "Preserve all outputs exactly.",
            "protectedCode": "def evaluate(): return 1\n",
            "evaluator": "protected evaluator text",
            "context": "Keep the fixed seed.\n\nKeep the fixed seed.",
        }
        status, _headers, body = self.post("/api/v1/requests/preview", payload)
        self.assertEqual(status, 200, body.decode("utf-8"))
        preview = json.loads(body)
        self.assertEqual(preview["compactedContext"], "Keep the fixed seed.")
        self.assertTrue(preview["protectedFieldsUnchanged"])
        self.assertFalse(preview["providerCallsMade"])
        self.assertTrue(preview["fallback"]["available"])

    def test_evaluation_submission_is_visible_but_never_runs_or_stores(self) -> None:
        payload = {
            "taskName": "untrusted_candidate",
            "objective": "Improve runtime.",
            "taskContract": "The protected contract.",
            "program": "print('candidate')",
            "evaluator": "score candidate output",
            "context": "optional context",
        }
        status, _headers, body = self.post("/api/v1/evaluations", payload)
        self.assertEqual(status, 423)
        result = json.loads(body)
        self.assertEqual(result["status"], "blocked")
        self.assertFalse(result["requestStored"])
        self.assertFalse(result["candidateCodeExecuted"])
        self.assertFalse(result["providerCallsMade"])
        self.assertFalse(result["apiKeyAccepted"])
        self.assertNotIn(b"test-secret-must-never-be-returned", body)

    def test_rest_rejects_api_key_fields_without_echoing_values(self) -> None:
        payload = {"apiKey": "do-not-reflect-this-value"}
        status, _headers, body = self.post("/api/v1/requests/preview", payload)
        self.assertEqual(status, 400)
        self.assertNotIn(b"do-not-reflect-this-value", body)

        payload = {"context": "GEMINI_API_KEY=" + "x" * 24}
        status, _headers, body = self.post("/api/v1/requests/preview", payload)
        self.assertEqual(status, 400)
        self.assertNotIn(b"x" * 24, body)
        self.assertIn(b"Credential-like text", body)

    def test_dns_rebinding_host_and_cross_origin_requests_are_rejected(self) -> None:
        request = urllib.request.Request(self.base_url + "/api/v1/status", headers={"Host": "attacker.example"})
        with self.assertRaises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(request, timeout=10)
        self.assertEqual(caught.exception.code, 403)

        request = urllib.request.Request(
            self.base_url + "/api/v1/status",
            headers={"Origin": "https://attacker.example"},
        )
        with self.assertRaises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(request, timeout=10)
        self.assertEqual(caught.exception.code, 403)

    def test_catalog_and_static_validation_are_local_read_only_calls(self) -> None:
        status, _headers, body = self.get("/api/v1/catalog")
        self.assertEqual(status, 200)
        catalog = json.loads(body)
        self.assertTrue(any(item["kind"] == "task" for item in catalog))

        status, _headers, body = self.post("/api/v1/tasks/validate", {"name": "sonar_fusion"})
        self.assertEqual(status, 200, body.decode("utf-8"))
        results = json.loads(body)
        self.assertTrue(results[0]["ok"])

    def test_java_client_calls_readiness_without_a_key_parameter(self) -> None:
        completed = subprocess.run(
            [
                shutil.which("java"),
                "-cp",
                self.client_build_dir.name,
                "org.alphaevolve.studio.client.StudioApiExample",
                self.base_url,
            ],
            cwd=ROOT,
            text=True,
            capture_output=True,
            timeout=15,
            check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn("HTTP 200", completed.stdout)
        self.assertIn('"executionAllowed": false', completed.stdout)
        self.assertIn("No API key was supplied", completed.stdout)
        self.assertNotIn("test-secret-must-never-be-returned", completed.stdout)

    def test_task_scaffold_route_is_restricted_to_workspace_tasks(self) -> None:
        name = f"api_test_{os.getpid()}_{int(time.time())}"
        task_dir = ROOT / "tasks" / name
        try:
            status, _headers, body = self.post("/api/v1/tasks", {"name": name, "template": "python"})
            self.assertEqual(status, 201, body.decode("utf-8"))
            self.assertTrue(task_dir.is_dir())
            self.assertTrue((task_dir / "program.py").is_file())
        finally:
            shutil.rmtree(task_dir, ignore_errors=True)

        status, _headers, body = self.post("/api/v1/tasks", {"name": "../escape", "template": "python"})
        self.assertEqual(status, 400)
        self.assertFalse((ROOT.parent / "escape").exists())


if __name__ == "__main__":
    unittest.main()
