from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import request_optimizer  # noqa: E402


class RequestPreviewTests(unittest.TestCase):
    def test_only_exact_duplicate_context_paragraphs_are_removed(self) -> None:
        original = "Keep behavior stable.\n\nTry the vectorized path.\n\nKeep behavior stable."
        compacted, removed = request_optimizer.compact_context(original)
        self.assertEqual(compacted, "Keep behavior stable.\n\nTry the vectorized path.")
        self.assertEqual(removed, ["Keep behavior stable."])

    def test_case_and_inner_whitespace_differences_are_not_fuzzy_matched(self) -> None:
        original = "Keep behavior stable.\n\nkeep behavior stable.\n\nKeep  behavior stable."
        compacted, removed = request_optimizer.compact_context(original)
        self.assertEqual(compacted, original)
        self.assertEqual(removed, [])

    def test_preview_preserves_protected_fields_and_original_fallback(self) -> None:
        payload = {
            "objective": "Reduce runtime without changing outputs.",
            "taskContract": "The score must be deterministic.",
            "protectedCode": "def evaluate(): return 1\n",
            "evaluator": "evaluate the protected score",
            "context": "Use fixed seeds.\n\nUse fixed seeds.",
        }
        result = request_optimizer.preview_request(payload)
        self.assertTrue(result["protectedFieldsUnchanged"])
        self.assertEqual(result["originalContext"], payload["context"])
        self.assertEqual(result["compactedContext"], "Use fixed seeds.")
        self.assertTrue(result["fallback"]["available"])
        self.assertEqual(result["fallback"]["mode"], "original-request")
        self.assertFalse(result["providerCallsMade"])
        self.assertFalse(result["taskFilesWritten"])
        self.assertEqual(
            result["protectedFieldSha256"]["taskContract"],
            __import__("hashlib").sha256(payload["taskContract"].encode()).hexdigest(),
        )

    def test_no_duplicates_leaves_context_byte_for_byte_unchanged(self) -> None:
        context = "alpha\r\n\r\nbeta\n gamma"
        compacted, removed = request_optimizer.compact_context(context)
        self.assertEqual(compacted, context)
        self.assertEqual(removed, [])

    def test_credential_fields_and_unknown_fields_are_rejected_without_echo(self) -> None:
        with self.assertRaisesRegex(ValueError, "Credential fields"):
            request_optimizer.preview_request({"apiKey": "never-return-this"})
        with self.assertRaisesRegex(ValueError, "Credential-like text"):
            request_optimizer.preview_request({"context": "GEMINI_API_KEY=" + "x" * 20})
        with self.assertRaisesRegex(ValueError, "Unknown request field"):
            request_optimizer.preview_request({"shell": "rm -rf /"})

    def test_request_body_size_is_bounded(self) -> None:
        with self.assertRaisesRegex(ValueError, "byte limit"):
            request_optimizer.preview_request({"context": "x" * (request_optimizer.MAX_FIELD_BYTES + 1)})

    def test_stdin_json_protocol_returns_machine_readable_preview(self) -> None:
        payload = {"objective": "optimize", "context": "repeat\n\nrepeat"}
        completed = subprocess.run(
            [sys.executable, str(ROOT / "request_optimizer.py"), "--stdin-json"],
            input=json.dumps(payload),
            text=True,
            capture_output=True,
            cwd=ROOT,
            check=False,
            env={"PATH": __import__("os").environ.get("PATH", ""), "PYTHONDONTWRITEBYTECODE": "1"},
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        result = json.loads(completed.stdout)
        self.assertEqual(result["compactedContext"], "repeat")
        self.assertEqual(result["metrics"]["duplicateBlocksRemoved"], 1)
        self.assertFalse(result["providerCallsMade"])


if __name__ == "__main__":
    unittest.main()
