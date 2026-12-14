"""Every bridge operation, by name, through the real stdin -> stdout entry point.

The tests that drive the HTTP facade need a JDK, and the Python tests that
cover the bridge call handlers in-process. On a machine without a JDK nothing
walks the operation table, so an operation dropped from ``OPERATIONS`` or a
name that drifts between the Java routes and the Python registry goes
unnoticed. Here one valid envelope per operation goes through
``studio_api.main`` against a temporary ledger.
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import re
import sys
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import studio_api  # noqa: E402
from studio_council import build_task_context, run_offline_council  # noqa: E402

TASK = "interval_scheduling_qaoa"
SERVER_KEY = "bridge-operation-table"
CONFIG_SHA256 = hashlib.sha256(b"studio bridge operation table").hexdigest()
JAVA_SERVER = ROOT / "local_studio/src/main/java/org/alphaevolve/studio/local/LocalStudioServer.java"
#: ``aspects.describe`` is bridge-only: the Java facade has no route for it.
BRIDGE_ONLY = frozenset({"aspects.describe"})


def bridge(envelope: dict[str, Any]) -> tuple[int, Any]:
    """Send one envelope through the entry point the Java facade calls."""
    stdin = io.TextIOWrapper(io.BytesIO(json.dumps(envelope).encode("utf-8")), encoding="utf-8")
    stdout = io.StringIO()
    with mock.patch.object(sys, "stdin", stdin), contextlib.redirect_stdout(stdout):
        code = studio_api.main([])
    if code != 0:
        raise AssertionError(f"studio_api.main exited with {code}")
    payload = json.loads(stdout.getvalue())
    return payload["status"], payload["body"]


class BridgeOperationTableTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        environment = mock.patch.dict(os.environ, {"STUDIO_LEDGER_DB": str(Path(directory.name) / "ledger.sqlite3")})
        environment.start()
        self.addCleanup(environment.stop)
        self.state: dict[str, str] = {}

    def test_every_operation_answers_a_valid_envelope(self) -> None:
        transcript = run_offline_council(build_task_context(ROOT / "tasks" / TASK, intent="local_solve", repo=ROOT))
        server = {
            "serverKey": SERVER_KEY,
            "kind": "local_workbench",
            "displayName": "Bridge operation table",
            "baseUrl": "http://127.0.0.1:8765",
            "version": "0.2.0",
            "status": "online",
        }
        run = {
            "idempotencyKey": "bridge-table-run-0001",
            "serverKey": SERVER_KEY,
            "runKind": "solve",
            "taskName": TASK,
            "status": "ok",
            "durationMs": 12,
            "workVerified": True,
        }
        score = {
            "idempotencyKey": "bridge-table-score-0001",
            "subjectKind": "solver",
            "subjectId": "qaoa",
            "taskName": TASK,
            "metricName": "objective",
            "metricValue": 23.0,
            "direction": "maximize",
            "trustTier": "local_simulator",
            "backend": "local classical statevector simulation",
            "configSha256": CONFIG_SHA256,
            "evidence": "bridge operation table",
        }
        # (operation, request, expected status, expected field; None means a list)
        steps: list[tuple[str, Callable[[], dict[str, Any]], int, str | None]] = [
            ("ledger.stats", lambda: {"query": {}}, 200, "counts"),
            ("servers.list", lambda: {"query": {}}, 200, None),
            ("servers.upsert", lambda: {"query": {}, "body": server}, 201, "serverKey"),
            ("servers.get", lambda: {"query": {}, "path": {"serverKey": SERVER_KEY}}, 200, "serverKey"),
            ("runs.list", lambda: {"query": {}}, 200, None),
            ("runs.create", lambda: {"query": {}, "body": run}, 201, "idempotencyKey"),
            ("scores.list", lambda: {"query": {}}, 200, None),
            (
                "scores.create",
                lambda: {"query": {}, "body": {**score, "runId": self.state["runId"]}},
                201,
                "metricValue",
            ),
            ("scores.rankings", lambda: {"query": {"taskName": TASK}}, 200, "rankings"),
            ("scores.summary", lambda: {"query": {}}, 200, "totalScores"),
            ("health.summary", lambda: {"query": {}}, 200, "runs"),
            ("solves.create", lambda: {"query": {}, "body": {"taskName": TASK, "record": False}}, 200, "solve"),
            (
                "council.deliberate",
                lambda: {"query": {}, "body": {"taskName": TASK, "intent": "task_review", "record": False}},
                200,
                "transcript",
            ),
            ("aspects.describe", lambda: {"query": {}, "body": None}, 200, "codecs"),
            (
                "council.promptPack",
                lambda: {"query": {}, "body": {"taskName": TASK, "intent": "prompt_pack"}},
                200,
                "format",
            ),
            ("council.ingest", lambda: {"query": {}, "body": {"transcript": transcript}}, 201, "accepted"),
            ("council.list", lambda: {"query": {}}, 200, None),
            ("council.get", lambda: {"query": {}, "path": {"sessionId": self.state["sessionId"]}}, 200, "id"),
        ]
        for op, request, status, field in steps:
            with self.subTest(op=op):
                got, body = bridge({"op": op, **request()})
                self.assertEqual(got, status, body)
                if field is None:
                    self.assertIsInstance(body, list)
                else:
                    self.assertIn(field, body)
                if op == "runs.create":
                    self.state["runId"] = body["id"]
                elif op == "council.ingest":
                    self.state["sessionId"] = body["session"]["id"]
        self.assertEqual({op for op, *_ in steps}, set(studio_api.OPERATIONS))

    def test_the_java_routes_name_exactly_the_operations_the_registry_has(self) -> None:
        text = JAVA_SERVER.read_text(encoding="utf-8")
        namespaces = {op.split(".", 1)[0] for op in studio_api.OPERATIONS}
        named = {
            name for name in re.findall(r'"([a-z][a-zA-Z]*\.[a-zA-Z]+)"', text) if name.split(".", 1)[0] in namespaces
        }
        self.assertEqual(named, set(studio_api.OPERATIONS) - BRIDGE_ONLY)

    def test_an_unknown_operation_is_rejected(self) -> None:
        status, body = bridge({"op": "runs.delete", "query": {}, "body": None})
        self.assertEqual(status, 400)
        self.assertEqual(body["code"], "invalid_request")


if __name__ == "__main__":
    unittest.main()
