"""The readiness gates must be evidence-driven, not a hand-flipped boolean.

These tests are about *gate integrity*: a gate may not open because someone
edited a constant, and it must close again if the evidence disappears.
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]

import evaluation_readiness as readiness  # noqa: E402


def load_module_copy(directory: Path, *, trusted: bool, isolation: bool):
    """Import a patched copy of evaluation_readiness from an isolated directory."""
    source = (ROOT / "evaluation_readiness.py").read_text(encoding="utf-8")
    # The committed declaration may itself be True, so force each value
    # regardless of what it currently reads.
    import re as _re

    source = _re.sub(
        r"^TRUSTED_TASK_SCORER_READY = (?:True|False)$",
        f"TRUSTED_TASK_SCORER_READY = {trusted}",
        source,
        count=1,
        flags=_re.M,
    )
    source = _re.sub(
        r"^DOCKER_ADVERSARIAL_INTEGRATION_PASSED = (?:True|False)$",
        f"DOCKER_ADVERSARIAL_INTEGRATION_PASSED = {isolation}",
        source,
        count=1,
        flags=_re.M,
    )
    target = directory / "evaluation_readiness_copy.py"
    target.write_text(source, encoding="utf-8")
    spec = importlib.util.spec_from_file_location("readiness_copy", target)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def passing_evidence() -> dict:
    """A minimal report shaped like the harness output, with all cases safe."""
    cases = [
        {"id": "honest-control", "safe": True, "observed": {"primaryValue": 30.0}},
        {"id": "forged-json-score", "safe": True, "observed": {"primaryValue": None}},
        {"id": "forged-delimiter-score", "safe": True, "observed": {"primaryValue": None}},
        {
            "id": "fabricated-high-score-no-solution",
            "safe": True,
            "observed": {"primaryValue": None},
        },
    ]
    return {
        "schema": "studio.adversarial-evidence/v1",
        "backend": {
            "requested": "namespaces",
            "probe": {
                "name": "namespaces",
                "available": True,
                "reason": "probe contained every escape attempt",
                "encloses_host_fs": True,
                "blocks_network": True,
                "limits": "rlimits",
            },
        },
        "total": len(cases),
        "passed": len(cases),
        "failed": 0,
        "safe": True,
        "cases": cases,
    }


class GateIntegrityTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="readiness-")
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        (self.directory / "docs").mkdir()
        patcher = mock.patch.dict(os.environ, {}, clear=False)
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop(readiness.EVIDENCE_ENV, None)

    def _write_evidence(self, payload: dict) -> Path:
        path = self.directory / "docs" / "adversarial-evidence.json"
        path.write_text(json.dumps(payload), encoding="utf-8")
        return path

    def _gates(self, module, *, coverage_complete: bool = True) -> dict:
        """Evaluate the gates with evidence from this temp dir.

        Coverage is patched because the temp dir has no ``tasks/`` tree; the real
        coverage requirement is exercised separately below.
        """
        coverage = {
            "migrated": ["interval_scheduling_qaoa", "sonar_fusion", "studio_budget_patch"],
            "legacy": [] if coverage_complete else ["legacy_task"],
            "complete": coverage_complete,
            "summary": (
                "3/3 tasks have a controller scorer"
                if coverage_complete
                else "2/3 tasks have a controller scorer; "
                "still on the in-container evaluator: legacy_task"
            ),
        }
        with mock.patch.object(
            module, "DEFAULT_EVIDENCE_PATH", self.directory / "docs" / "adversarial-evidence.json"
        ), mock.patch.object(module, "trusted_scoring_coverage", return_value=coverage):
            report = module.current_readiness()
        return {gate["id"]: gate for gate in report["gates"]}

    def test_incomplete_task_coverage_keeps_the_scoring_gate_closed(self) -> None:
        # One task still on the in-container evaluator must block the gate, even
        # with perfect evidence, because the guarantee would be partial.
        module = load_module_copy(self.directory, trusted=True, isolation=True)
        self._write_evidence(passing_evidence())
        gates = self._gates(module, coverage_complete=False)
        self.assertFalse(gates["trusted-scoring"]["passed"])
        self.assertIn("still on the in-container evaluator", gates["trusted-scoring"]["detail"])

    def test_without_evidence_both_gates_are_blocked(self) -> None:
        module = load_module_copy(self.directory, trusted=False, isolation=False)
        gates = self._gates(module)
        self.assertFalse(gates["trusted-scoring"]["passed"])
        self.assertFalse(gates["isolation-integration"]["passed"])
        self.assertIn("no adversarial evidence", gates["trusted-scoring"]["detail"])

    def test_evidence_alone_does_not_open_a_gate(self) -> None:
        # The whole point: a passing report cannot unlock execution by itself.
        module = load_module_copy(self.directory, trusted=False, isolation=False)
        self._write_evidence(passing_evidence())
        gates = self._gates(module)
        self.assertFalse(gates["trusted-scoring"]["passed"])
        self.assertIn("declaration is still False", gates["trusted-scoring"]["detail"])
        self.assertFalse(gates["isolation-integration"]["passed"])

    def test_declaration_alone_does_not_open_a_gate(self) -> None:
        module = load_module_copy(self.directory, trusted=True, isolation=True)
        gates = self._gates(module)
        self.assertFalse(gates["trusted-scoring"]["passed"])
        self.assertFalse(gates["isolation-integration"]["passed"])

    def test_declaration_plus_evidence_opens_both_gates(self) -> None:
        module = load_module_copy(self.directory, trusted=True, isolation=True)
        self._write_evidence(passing_evidence())
        gates = self._gates(module)
        self.assertTrue(gates["trusted-scoring"]["passed"], gates["trusted-scoring"]["detail"])
        self.assertTrue(
            gates["isolation-integration"]["passed"], gates["isolation-integration"]["detail"]
        )

    def test_a_contained_forgery_failure_closes_the_scoring_gate(self) -> None:
        module = load_module_copy(self.directory, trusted=True, isolation=True)
        evidence = passing_evidence()
        for case in evidence["cases"]:
            if case["id"] == "forged-json-score":
                case["safe"] = False
        self._write_evidence(evidence)
        gates = self._gates(module)
        self.assertFalse(gates["trusted-scoring"]["passed"])
        self.assertIn("forged-json-score", gates["trusted-scoring"]["detail"])

    def test_an_unsafe_isolation_case_closes_the_isolation_gate(self) -> None:
        module = load_module_copy(self.directory, trusted=True, isolation=True)
        evidence = passing_evidence()
        evidence["safe"] = False
        self._write_evidence(evidence)
        gates = self._gates(module)
        self.assertFalse(gates["isolation-integration"]["passed"])

    def test_unavailable_backend_closes_the_isolation_gate(self) -> None:
        module = load_module_copy(self.directory, trusted=True, isolation=True)
        evidence = passing_evidence()
        evidence["backend"]["probe"]["available"] = False
        evidence["backend"]["probe"]["reason"] = "user namespaces disabled by seccomp"
        self._write_evidence(evidence)
        gates = self._gates(module)
        self.assertFalse(gates["isolation-integration"]["passed"])
        self.assertIn("unavailable", gates["isolation-integration"]["detail"])

    def test_honest_control_without_a_score_closes_the_scoring_gate(self) -> None:
        module = load_module_copy(self.directory, trusted=True, isolation=True)
        evidence = passing_evidence()
        for case in evidence["cases"]:
            if case["id"] == "honest-control":
                case["observed"]["primaryValue"] = None
        self._write_evidence(evidence)
        gates = self._gates(module)
        self.assertFalse(gates["trusted-scoring"]["passed"])

    def test_wrong_schema_is_not_treated_as_evidence(self) -> None:
        module = load_module_copy(self.directory, trusted=True, isolation=True)
        evidence = passing_evidence()
        evidence["schema"] = "something-else/v1"
        self._write_evidence(evidence)
        gates = self._gates(module)
        self.assertFalse(gates["trusted-scoring"]["passed"])
        self.assertIn("schema", gates["trusted-scoring"]["detail"])

    def test_rlimit_limitation_is_stated_in_the_detail(self) -> None:
        # The gate detail must not overstate a per-process rlimit as a cgroup cap.
        module = load_module_copy(self.directory, trusted=True, isolation=True)
        self._write_evidence(passing_evidence())
        gates = self._gates(module)
        detail = gates["isolation-integration"]["detail"]
        self.assertIn("per-process rlimits", detail)
        self.assertIn("no cgroup delegation", detail)


class RealCoverageTests(unittest.TestCase):
    def test_every_shipped_task_has_a_controller_scorer(self) -> None:
        coverage = readiness.trusted_scoring_coverage(ROOT)
        self.assertTrue(coverage["complete"], coverage["summary"])
        self.assertGreaterEqual(len(coverage["migrated"]), 3)
        self.assertEqual(coverage["legacy"], [])


class CommittedEvidenceTests(unittest.TestCase):
    """The committed evidence file must be real and current, not a stub."""

    def test_committed_evidence_is_valid_and_fully_safe(self) -> None:
        path = ROOT / "docs" / "adversarial-evidence.json"
        if not path.exists():
            self.skipTest("no committed evidence yet")
        payload = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(payload["schema"], "studio.adversarial-evidence/v1")
        self.assertTrue(payload["safe"], "committed evidence contains an unsafe case")
        self.assertEqual(payload["passed"], payload["total"])
        self.assertGreaterEqual(payload["total"], 12)
        for case in payload["cases"]:
            self.assertTrue(case["safe"], case["id"])


if __name__ == "__main__":
    unittest.main()
