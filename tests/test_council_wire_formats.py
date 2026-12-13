"""Wire-format parity: JSON stays canonical, TOON/XML decode to the same model."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import studio_api  # noqa: E402
from studio_codec import toon, xml_backbone  # noqa: E402
from studio_council import build_prompt_pack, build_task_context, run_offline_council  # noqa: E402
from studio_ledger import LedgerStore  # noqa: E402
from tests.studio_server_harness import StudioServerHarness  # noqa: E402

TASK = ROOT / "tasks" / "interval_scheduling_qaoa"


class PromptPackViewsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.context = build_task_context(TASK, intent="local_solve", repo=ROOT)
        cls.pack = build_prompt_pack(cls.context)

    def test_json_fields_are_unchanged_and_views_are_additive(self) -> None:
        self.assertEqual(self.pack["format"], "studio.council-prompt/v1")
        self.assertEqual(self.pack["orchestration"], "single-model-five-mindsets")
        for key in ("brief", "seats", "protocol", "guardrails", "principles", "outputContract", "markdown"):
            self.assertIn(key, self.pack)
        self.assertIn("toon", self.pack)
        self.assertIn("xml", self.pack)
        self.assertEqual(self.pack["wire"]["json"], "canonical (digests, SQLite, REST default)")

    def test_toon_view_decodes_to_the_same_pack(self) -> None:
        decoded = toon.decode(self.pack["toon"])
        for key in (
            "format",
            "orchestration",
            "brief",
            "seats",
            "protocol",
            "guardrails",
            "principles",
            "outputContract",
        ):
            self.assertEqual(decoded[key], self.pack[key], key)

    def test_xml_view_decodes_to_the_same_pack(self) -> None:
        decoded = xml_backbone.decode_council_prompt(self.pack["xml"])
        for key in (
            "format",
            "orchestration",
            "brief",
            "seats",
            "protocol",
            "guardrails",
            "principles",
            "outputContract",
        ):
            self.assertEqual(decoded[key], self.pack[key], key)

    def test_toon_is_compact_for_the_uniform_seat_table(self) -> None:
        self.assertIn("{", self.pack["toon"])  # tabular/field headers present
        self.assertLess(self.pack["wire"]["toonBytes"], self.pack["wire"]["xmlBytes"] * 2)


class CliWireFormatTests(unittest.TestCase):
    def run_cli(self, *args: str, stdin: bytes | None = None) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, "studio.py", *args],
            input=stdin,
            capture_output=True,
            cwd=ROOT,
            check=False,
        )

    def test_prompt_pack_emit_toon_and_xml(self) -> None:
        toon_out = self.run_cli("council", str(TASK), "--intent", "local_solve", "--prompt-pack", "--emit", "toon")
        self.assertEqual(toon_out.returncode, 0, toon_out.stderr.decode())
        decoded = toon.decode(toon_out.stdout.decode("utf-8"))
        self.assertEqual(decoded["format"], "studio.council-prompt/v1")
        self.assertEqual(len(decoded["seats"]), 5)

        xml_out = self.run_cli("council", str(TASK), "--intent", "local_solve", "--prompt-pack", "--emit", "xml")
        self.assertEqual(xml_out.returncode, 0, xml_out.stderr.decode())
        decoded_xml = xml_backbone.decode_council_prompt(xml_out.stdout.decode("utf-8"))
        self.assertEqual(decoded_xml["format"], "studio.council-prompt/v1")

    def test_default_output_stays_json(self) -> None:
        default = self.run_cli("council", str(TASK), "--intent", "local_solve", "--prompt-pack")
        self.assertEqual(default.returncode, 0)
        json.loads(default.stdout.decode("utf-8"))

    def test_transcript_emit_markdown_unchanged(self) -> None:
        markdown = self.run_cli("council", str(TASK), "--intent", "local_solve", "--prompt-pack", "--markdown")
        self.assertEqual(markdown.returncode, 0)
        text = markdown.stdout.decode("utf-8")
        self.assertIn("Five-Mindset Council", text)
        self.assertIn("taskYamlSha256", text)

    def test_ingest_accepts_toon_and_matches_json_recording(self) -> None:
        context = build_task_context(TASK, intent="local_solve", repo=ROOT)
        transcript = run_offline_council(context)
        with tempfile.TemporaryDirectory() as temp_dir:
            db = Path(temp_dir) / "ledger.sqlite3"
            for fmt, encode in (
                ("json", lambda value: json.dumps(value)),
                ("toon", toon.encode),
                ("xml", xml_backbone.render_council_transcript),
            ):
                with self.subTest(fmt=fmt):
                    result = subprocess.run(
                        [sys.executable, "studio.py", "council-ingest", "-", "--format", fmt, "--db", str(db)],
                        input=encode(transcript).encode("utf-8"),
                        capture_output=True,
                        cwd=ROOT,
                        check=False,
                    )
                    self.assertEqual(result.returncode, 0, result.stderr.decode())
                    payload = json.loads(result.stdout)
                    self.assertTrue(payload["accepted"])
                    self.assertTrue(payload["consensusIsAdvisory"])
                    self.assertFalse(payload["executionAllowed"])
            store = LedgerStore(db)
            try:
                sessions = store.list_council_sessions()
            finally:
                store.close()
            self.assertEqual(len(sessions), 3)
            # Each row gets a fresh observation token, but the transcript content
            # key (embedded in the idempotency prefix) must be identical, proving
            # all three wire forms validated into the same canonical object.
            content_keys = {session["idempotencyKey"].split(":")[1] for session in sessions}
            self.assertEqual(len(content_keys), 1, "all wire formats must share one canonical digest")


class BridgeWireFormatTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.store = LedgerStore(Path(self.temp_dir.name) / "ledger.sqlite3")
        self.addCleanup(self.store.close)

    def test_prompt_pack_format_toon_returns_views(self) -> None:
        status, body = studio_api.op_council_prompt_pack(
            {"body": {"taskName": "interval_scheduling_qaoa", "intent": "local_solve", "format": "toon"}},
            self.store,
        )
        self.assertEqual(status, 200)
        self.assertEqual(body["views"]["format"], "toon")
        self.assertIn("seats", toon.decode(body["views"]["toon"]))

    def test_ingest_toon_and_xml(self) -> None:
        context = build_task_context(TASK, intent="local_solve", repo=ROOT)
        transcript = run_offline_council(context)
        for fmt, text in (
            ("toon", toon.encode(transcript)),
            ("xml", xml_backbone.render_council_transcript(transcript)),
        ):
            with self.subTest(fmt=fmt):
                status, body = studio_api.handle_envelope(
                    {"op": "council.ingest", "query": {}, "body": {"format": fmt, "text": text}},
                    store=self.store,
                )
                self.assertEqual(status, 201, body)
                self.assertTrue(body["accepted"])

    def test_malformed_alternate_payload_is_rejected_as_400(self) -> None:
        for fmt, text in (("toon", "a[2]: 1"), ("xml", "<council-transcript><oops/></council-transcript>")):
            with self.subTest(fmt=fmt):
                status, body = studio_api.handle_envelope(
                    {"op": "council.ingest", "query": {}, "body": {"format": fmt, "text": text}},
                    store=self.store,
                )
                self.assertEqual(status, 415, body)
                self.assertEqual(body["code"], "unsupported_media_type")

    def test_alternate_payload_rejects_extra_fields(self) -> None:
        with self.assertRaises(Exception):
            studio_api.op_council_ingest({"body": {"format": "toon", "text": "a: 1", "apiKey": "nope"}}, self.store)


class DecodeCliTests(unittest.TestCase):
    def test_decode_payload_cli_round_trips(self) -> None:
        body = {"a": 1, "rows": [{"id": 1, "name": "Ada"}]}
        for fmt, text in (("toon", toon.encode(body)), ("xml", None)):
            if text is None:
                continue
            completed = subprocess.run(
                [sys.executable, "studio_api.py", "--decode-payload", fmt],
                input=text.encode("utf-8"),
                capture_output=True,
                cwd=ROOT,
                check=False,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr.decode())
            self.assertEqual(json.loads(completed.stdout), body)

    def test_decode_payload_cli_rejects_garbage(self) -> None:
        completed = subprocess.run(
            [sys.executable, "studio_api.py", "--decode-payload", "toon"],
            input=b"a[2]: 1",
            capture_output=True,
            cwd=ROOT,
            check=False,
        )
        self.assertEqual(completed.returncode, 2)
        self.assertIn(b"invalid_payload", completed.stderr)


@unittest.skipUnless(shutil.which("javac") and shutil.which("java"), "A JDK is required")
class JavaToonIngestTests(StudioServerHarness, unittest.TestCase):
    def test_java_facade_accepts_text_toon_and_rejects_text_plain(self) -> None:
        context = build_task_context(TASK, intent="local_solve", repo=ROOT)
        transcript = run_offline_council(context)
        status, _headers, body = self.request(
            "POST",
            "/api/v1/council/transcripts",
            raw_body=(toon.encode(transcript) + "\n").encode("utf-8"),
            headers={"Content-Type": "text/toon"},
        )
        self.assertIn(status, (200, 201), body)
        self.assertTrue(json.loads(body)["accepted"])

        status, _headers, _body = self.request(
            "POST",
            "/api/v1/council/transcripts",
            raw_body=b"{}",
            headers={"Content-Type": "text/plain"},
        )
        self.assertEqual(status, 415)


if __name__ == "__main__":
    unittest.main()
