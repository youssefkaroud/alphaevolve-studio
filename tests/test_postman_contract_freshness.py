"""Keep the Newman smoke-test collection honest about live readiness state.

The CI smoke test executes ``postman/AlphaEvolve-Studio-Local.postman_collection.json``
against a real server. When a gate flips, the collection is the last place that
notices -- but only in CI, minutes after the fact. These tests compare the
collection's assertions with the readiness document the server actually serves,
so a stale assertion fails fast in the normal test run instead.
"""

from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

import evaluation_readiness

COLLECTION = Path("postman/AlphaEvolve-Studio-Local.postman_collection.json")


def _readiness_items() -> list[dict]:
    data = json.loads(COLLECTION.read_text(encoding="utf-8"))
    return [item for item in data["item"] if item["name"].startswith("GET Readiness")]


def _script_text(item: dict) -> str:
    chunks = []
    for event in item.get("event", []):
        chunks.extend(event.get("script", {}).get("exec", []))
    return "\n".join(chunks)


class PostmanReadinessContractTests(unittest.TestCase):
    def test_collection_has_exactly_one_readiness_request(self) -> None:
        self.assertEqual(len(_readiness_items()), 1)

    def test_execution_allowed_assertion_matches_fail_closed_state(self) -> None:
        """executionAllowed must still be asserted false, and must still be false."""
        readiness = evaluation_readiness.current_readiness()
        self.assertFalse(
            readiness["executionAllowed"],
            "Candidate execution became allowed; the Postman contract asserts it is blocked.",
        )
        script = _script_text(_readiness_items()[0])
        self.assertRegex(
            script,
            r"body\.executionAllowed\)\.to\.eql\(false\)",
            "The collection no longer asserts executionAllowed is false.",
        )

    def test_gate_assertions_match_live_gate_state(self) -> None:
        """Every ``gates['id'].passed`` assertion must match the served value."""
        readiness = evaluation_readiness.current_readiness()
        live = {gate["id"]: gate for gate in readiness["gates"]}

        script = _script_text(_readiness_items()[0])
        assertions = re.findall(
            r"gates\['([^']+)'\]\.passed\)\.to\.eql\((true|false)\)", script
        )
        self.assertTrue(assertions, "No gate assertions found in the readiness script.")

        for gate_id, expected in assertions:
            with self.subTest(gate=gate_id):
                self.assertIn(
                    gate_id,
                    live,
                    f"Collection asserts gate '{gate_id}' which the readiness report does not serve.",
                )
                self.assertEqual(
                    live[gate_id]["passed"],
                    expected == "true",
                    f"Collection asserts {gate_id}.passed={expected}, "
                    f"but the server serves {live[gate_id]['passed']}. Update the Postman collection.",
                )

    def test_gate_status_assertions_match_live_gate_state(self) -> None:
        readiness = evaluation_readiness.current_readiness()
        live = {gate["id"]: gate for gate in readiness["gates"]}

        script = _script_text(_readiness_items()[0])
        assertions = re.findall(r"gates\['([^']+)'\]\.status\)\.to\.eql\('([^']+)'\)", script)
        for gate_id, expected in assertions:
            with self.subTest(gate=gate_id):
                self.assertEqual(live[gate_id]["status"], expected)

    def test_trusted_scoring_gate_lists_all_task_coverage(self) -> None:
        """The flipped gate must keep full coverage, not a partial pass."""
        readiness = evaluation_readiness.current_readiness()
        live = {gate["id"]: gate for gate in readiness["gates"]}
        self.assertTrue(live["trusted-scoring"]["passed"])
        self.assertEqual(live["trusted-scoring"]["status"], "ready")
        self.assertTrue(evaluation_readiness.trusted_scoring_coverage()["complete"])


if __name__ == "__main__":
    unittest.main()
