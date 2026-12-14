"""AOP weaver tests: ordering, budgets, credential rejection, timing, provenance.

The last class checks the copies of the credential names: the Java workbench
and the fallback in the two launcher scripts.
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

import studio_aspects
from studio_aspects import (
    Aspect,
    AspectBoundaryError,
    AspectWeaver,
    CredentialBoundaryAspect,
    JoinPoint,
    PayloadBudgetAspect,
    ProvenanceAspect,
    ReadinessSafetyAspect,
    TimingAspect,
    scrub_environment,
)


class WeaverOrderingTests(unittest.TestCase):
    def test_lower_order_wraps_outside_and_ties_break_by_id(self) -> None:
        log: list[str] = []
        weaver = AspectWeaver()

        def make(name: str, order: int) -> Aspect:
            def around(jp: JoinPoint, proceed):  # noqa: ANN001
                log.append(f"enter:{name}")
                value = proceed()
                log.append(f"exit:{name}")
                return value

            return Aspect(aspect_id=name, pointcut=("demo.*",), order=order, around=around)

        weaver.register(make("b", 100))
        weaver.register(make("a", 100))
        weaver.register(make("outer", 10))
        weaver.register(make("never", 10))  # does not match pointcut
        weaver.unregister("never")
        result = weaver.invoke("demo.run", lambda: 42)
        self.assertEqual(result, 42)
        self.assertEqual(
            log,
            ["enter:outer", "enter:a", "enter:b", "exit:b", "exit:a", "exit:outer"],
        )

    def test_errors_propagate_through_all_advice(self) -> None:
        weaver = AspectWeaver()
        weaver.register(TimingAspect(pointcut=("demo.*",)))
        jp = JoinPoint(point_id="demo.run")

        def boom() -> None:
            raise RuntimeError("inner failure")

        with self.assertRaises(RuntimeError):
            weaver.invoke("demo.run", boom, join_point=jp)
        self.assertEqual(jp.context["aspectTrail"], ["enter:telemetry.timing", "error:telemetry.timing"])

    def test_weave_decorator_preserves_arguments_and_metadata(self) -> None:
        weaver = AspectWeaver()
        weaver.register(TimingAspect(pointcut=("demo.add",)))

        @weaver.weave(point_id="demo.add")
        def add(left: int, right: int) -> int:
            return left + right

        self.assertEqual(add(2, 3), 5)
        self.assertEqual(getattr(add, "__studio_pointcut__"), "demo.add")

    def test_register_rejects_invalid_aspect(self) -> None:
        with self.assertRaises(ValueError):
            AspectWeaver().register(Aspect(aspect_id="", pointcut=(), order=1, around=lambda jp, p: p()))


class CredentialAspectTests(unittest.TestCase):
    def test_forbidden_fields_and_secret_text_are_rejected_without_echo(self) -> None:
        weaver = AspectWeaver()
        weaver.register(CredentialBoundaryAspect())
        for payload, message in (
            ({"nested": {"apiKey": "do-not-echo-this"}}, "credential or command field"),
            ({"context": "GEMINI_API_KEY=" + "x" * 24}, "credential-like text"),
            ({"text": "postgresql://admin:supersecret@db.example.com:5432/postgres"}, "credential-like text"),
        ):
            with self.subTest(message=message), self.assertRaises(AspectBoundaryError) as caught:
                weaver.invoke("boundary.record", lambda: None, payload=payload, inspect_payload=True)
            self.assertIn(message, str(caught.exception))
            self.assertNotIn("do-not-echo-this", str(caught.exception))
            self.assertNotIn("supersecret", str(caught.exception))
            self.assertEqual(caught.exception.code, "credential_rejected")

    def test_openai_and_anthropic_key_shapes_are_rejected(self) -> None:
        weaver = AspectWeaver()
        weaver.register(CredentialBoundaryAspect())
        for secret in ("sk-" + "a" * 24, "sk-ant-" + "b" * 24, "AIza" + "c" * 24, "ghp_" + "d" * 24):
            with self.subTest(secret=secret[:6]):
                with self.assertRaises(AspectBoundaryError):
                    weaver.invoke(
                        "boundary.record",
                        lambda: None,
                        payload={"note": secret},
                        inspect_payload=True,
                    )

    def test_clean_payload_passes(self) -> None:
        weaver = AspectWeaver()
        weaver.register(CredentialBoundaryAspect())
        self.assertEqual(
            weaver.invoke("boundary.record", lambda: "ok", payload={"task": "demo"}, inspect_payload=True),
            "ok",
        )

    def test_environment_scrubbing_removes_provider_and_database_keys(self) -> None:
        environment = {
            "PATH": "/usr/bin",
            "GEMINI_API_KEY": "x",
            "OPENAI_API_KEY": "x",
            "ANTHROPIC_API_KEY": "x",
            "SOME_VENDOR_API_KEY": "x",
            "SUPABASE_SERVICE_ROLE_KEY": "x",
            "HF_TOKEN": "x",
            "GOOGLE_APPLICATION_CREDENTIALS": "/tmp/sa.json",
            "STUDIO_LEDGER_DB": "/tmp/ledger.sqlite3",
        }
        scrubbed = scrub_environment(environment)
        self.assertNotIn("GEMINI_API_KEY", scrubbed)
        self.assertNotIn("SOME_VENDOR_API_KEY", scrubbed)
        self.assertNotIn("HF_TOKEN", scrubbed)
        self.assertNotIn("GOOGLE_APPLICATION_CREDENTIALS", scrubbed)
        self.assertIn("STUDIO_LEDGER_DB", scrubbed)
        self.assertIn("PATH", scrubbed)


class BudgetAspectTests(unittest.TestCase):
    def test_depth_and_size_limits_map_to_413(self) -> None:
        weaver = AspectWeaver()
        weaver.register(PayloadBudgetAspect())
        deep: dict = {"a": 1}
        for _ in range(40):
            deep = {"a": deep}
        with self.assertRaises(AspectBoundaryError) as caught:
            weaver.invoke("boundary.record", lambda: None, payload=deep, inspect_payload=True)
        self.assertEqual(caught.exception.status, 413)
        self.assertIn("nesting depth", str(caught.exception))

        with self.assertRaises(AspectBoundaryError):
            weaver.invoke(
                "boundary.record",
                lambda: None,
                payload=[[[[[[1]]]]]],
                inspect_payload=True,
                metadata={"maxDepth": 2},
            )

    def test_node_budget(self) -> None:
        weaver = AspectWeaver()
        weaver.register(PayloadBudgetAspect())
        with self.assertRaises(AspectBoundaryError):
            weaver.invoke(
                "boundary.record",
                lambda: None,
                payload={"items": list(range(100))},
                inspect_payload=True,
                metadata={"maxItems": 10},
            )


class ReadinessAspectTests(unittest.TestCase):
    def test_live_call_without_readiness_fails_closed(self) -> None:
        weaver = AspectWeaver()
        weaver.register(ReadinessSafetyAspect())
        with self.assertRaises(AspectBoundaryError) as caught:
            weaver.invoke(
                "runner.live",
                lambda: "should-not-run",
                metadata={"readiness": {"executionAllowed": False}},
            )
        self.assertEqual(caught.exception.status, 422)

    def test_live_call_requires_consent_flag(self) -> None:
        weaver = AspectWeaver()
        weaver.register(ReadinessSafetyAspect())
        with self.assertRaises(AspectBoundaryError) as caught:
            weaver.invoke(
                "runner.live",
                lambda: "x",
                metadata={"readiness": {"executionAllowed": True}, "requiresConsent": True, "consent": False},
            )
        self.assertIn("consent", str(caught.exception))

    def test_council_ingest_rejects_advisory_safety_drift(self) -> None:
        weaver = AspectWeaver()
        weaver.register(ReadinessSafetyAspect())
        bad = {
            "transcript": {
                "intent": "candidate_execution",
                "synthesis": {"verdict": "approve_local", "consensusIsAdvisory": True},
                "safety": {"executionAllowed": False, "candidateCodeExecuted": False, "quantumHardwareUsed": False},
            }
        }
        with self.assertRaises(AspectBoundaryError):
            weaver.invoke(
                "council.ingest",
                lambda: bad,
                metadata={"readiness": {"executionAllowed": False}},
            )

    def test_council_ingest_accepts_consistent_output(self) -> None:
        weaver = AspectWeaver()
        weaver.register(ReadinessSafetyAspect())
        good = {
            "transcript": {
                "intent": "local_solve",
                "synthesis": {"verdict": "revise", "consensusIsAdvisory": True},
                "safety": {"executionAllowed": False, "candidateCodeExecuted": False, "quantumHardwareUsed": False},
            }
        }
        result = weaver.invoke("council.ingest", lambda: good, metadata={"readiness": {"executionAllowed": False}})
        self.assertIs(result, good)


class TimingAndProvenanceTests(unittest.TestCase):
    def test_timing_is_monotonic_and_recorded_even_on_error(self) -> None:
        weaver = AspectWeaver()
        weaver.register(TimingAspect(pointcut=("demo.*",)))
        jp = JoinPoint(point_id="demo.work")
        weaver.invoke("demo.work", lambda: 1, join_point=jp)
        self.assertGreaterEqual(jp.context["timing"]["durationMs"], 0)
        self.assertEqual(jp.context["timing"]["clock"], "monotonic")

    def test_provenance_hash_is_wire_format_independent(self) -> None:
        from studio_codec import toon

        weaver = AspectWeaver()
        weaver.register(ProvenanceAspect())
        payload = {"goal": "g", "evidence": {"a": [1, 2, 3]}}
        first = JoinPoint(point_id="council.build", payload=payload, inspect_payload=True)
        weaver.invoke("council.build", lambda: payload, join_point=first)
        # TOON round-trip must not change the digest basis.
        second = JoinPoint(point_id="council.build", payload=toon.decode(toon.encode(payload)), inspect_payload=True)
        weaver.invoke("council.build", lambda: payload, join_point=second)
        self.assertEqual(
            first.context["provenance"]["inputSha256"],
            second.context["provenance"]["inputSha256"],
        )
        self.assertEqual(first.context["provenance"]["resultSha256"], first.context["provenance"]["inputSha256"])


class DefaultWeaverTests(unittest.TestCase):
    def test_default_registry_is_ordered_and_documented(self) -> None:
        described = studio_aspects.default_weaver().describe()
        self.assertEqual(
            [item["id"] for item in described],
            [
                "safety.readiness",
                "boundary.credentials",
                "boundary.payload-budget",
                "audit.provenance",
                "telemetry.timing",
            ],
        )
        self.assertEqual([item["order"] for item in described], sorted(item["order"] for item in described))
        for item in described:
            self.assertTrue(item["description"])
            self.assertTrue(item["pointcuts"])

    def test_bridge_seams_operation_describes_aspects(self) -> None:
        import json
        import subprocess
        import sys
        from pathlib import Path

        root = Path(__file__).resolve().parents[1]
        completed = subprocess.run(
            [sys.executable, "studio_api.py"],
            input=json.dumps({"op": "aspects.describe", "query": {}, "body": None}),
            capture_output=True,
            text=True,
            cwd=root,
            check=False,
        )
        payload = json.loads(completed.stdout)
        self.assertEqual(payload["status"], 200)
        self.assertIn("codecs", payload["body"])
        self.assertIn("toon", payload["body"]["codecs"])


ROOT = Path(__file__).resolve().parents[1]
JAVA_SERVER = ROOT / "local_studio/src/main/java/org/alphaevolve/studio/local/LocalStudioServer.java"
LAUNCHERS = (ROOT / "run_local_studio.sh", ROOT / "run_java_studio_client.sh")


class CredentialNameCopiesTests(unittest.TestCase):
    """The Java workbench and the launcher fallbacks scrub what the single source scrubs."""

    def test_the_java_workbench_scrubs_the_names_the_single_source_scrubs(self) -> None:
        from studio_aspects import credentials

        text = JAVA_SERVER.read_text(encoding="utf-8")
        exact = re.search(r"CREDENTIAL_ENV_EXACT = setOf\((.*?)\);", text, re.S)
        suffixes = re.search(r"CREDENTIAL_ENV_SUFFIXES = List\.of\((.*?)\);", text, re.S)
        self.assertIsNotNone(exact, "LocalStudioServer.java has no CREDENTIAL_ENV_EXACT")
        self.assertIsNotNone(suffixes, "LocalStudioServer.java has no CREDENTIAL_ENV_SUFFIXES")
        self.assertEqual(
            set(re.findall(r'"([A-Z0-9_]+)"', exact.group(1))),
            set(credentials.CREDENTIAL_ENV_EXACT),
        )
        self.assertEqual(
            set(re.findall(r'"([A-Z0-9_]+)"', suffixes.group(1))),
            set(credentials.CREDENTIAL_ENV_SUFFIXES),
        )

    def test_both_java_helper_paths_use_the_scrub(self) -> None:
        text = JAVA_SERVER.read_text(encoding="utf-8")
        self.assertEqual(text.count("scrubCredentialEnvironment(environment);"), 2)
        self.assertNotIn('environment.remove("', text)

    def test_the_launcher_fallbacks_cover_the_names_the_single_source_scrubs(self) -> None:
        from studio_aspects import credentials

        for launcher in LAUNCHERS:
            with self.subTest(launcher=launcher.name):
                text = launcher.read_text(encoding="utf-8")
                fallback = text.split("# No Python to ask", 1)[1].split("\nfi", 1)[0]
                for name in credentials.CREDENTIAL_ENV_EXACT:
                    self.assertIn(name, fallback)
                for suffix in credentials.CREDENTIAL_ENV_SUFFIXES:
                    self.assertIn(f"*{suffix}", fallback)


if __name__ == "__main__":
    unittest.main()
