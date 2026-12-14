from __future__ import annotations

import copy
import hashlib
import json
import math
import re
import shutil
import sys
import unittest
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import studio  # noqa: E402
from studio_council import PRINCIPLES, TRANSCRIPT_SCHEMA_VERSION  # noqa: E402
from studio_council.context import INTENTS  # noqa: E402
from studio_council.engine import _CLAIM_KINDS, _VOTES  # noqa: E402
from studio_council.principles import RUBRIC  # noqa: E402
from studio_council.seats import SPECIALIST_SEATS  # noqa: E402
from studio_ledger import (  # noqa: E402
    COUNCIL_MODES,
    COUNCIL_VERDICTS,
    DIRECTIONS,
    RUN_KINDS,
    RUN_STATUSES,
    SEAT_IDS,
    SERVER_KINDS,
    SERVER_STATUSES,
    SUBJECT_KINDS,
    TRUST_TIERS,
)
from studio_ledger.domain import (  # noqa: E402
    DEFAULT_LIMIT,
    MAX_LIMIT,
    RUN_INPUT_FIELDS,
    SCORE_INPUT_FIELDS,
    SERVER_INPUT_FIELDS,
)
from tests.studio_server_harness import StudioServerHarness  # noqa: E402

OPENAPI_PATH = ROOT / "local_studio/web/openapi.yaml"
SWAGGER_DIR = ROOT / "local_studio/web/swagger"
SERVER_JAVA = ROOT / "local_studio/src/main/java/org/alphaevolve/studio/local/LocalStudioServer.java"


class _UniqueLoader(yaml.SafeLoader):
    pass


def _unique_mapping(loader: yaml.SafeLoader, node: yaml.MappingNode, deep: bool = False) -> dict:
    result = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in result:
            raise ValueError(f"Duplicate YAML key in OpenAPI document: {key!r}")
        result[key] = loader.construct_object(value_node, deep=deep)
    return result


_UniqueLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _unique_mapping)


def load_openapi_text(text: str) -> dict[str, Any]:
    return yaml.load(text, Loader=_UniqueLoader)


def load_openapi() -> dict[str, Any]:
    return load_openapi_text(OPENAPI_PATH.read_text(encoding="utf-8"))


def _defined_properties(
    spec: Mapping[str, Any], schema: Mapping[str, Any], seen: frozenset[str] = frozenset()
) -> set[str]:
    if "$ref" in schema:
        ref = schema["$ref"]
        if ref in seen:
            return set()
        target: Any = spec
        for part in ref[2:].split("/"):
            target = target[part.replace("~1", "/").replace("~0", "~")]
        return _defined_properties(spec, target, seen | {ref})
    props = set((schema.get("properties") or {}).keys())
    for branch in schema.get("allOf") or []:
        props |= _defined_properties(spec, branch, seen)
    return props


def assert_oas_instance(
    testcase: unittest.TestCase,
    spec: Mapping[str, Any],
    instance: Any,
    schema: Mapping[str, Any],
    path: str = "$",
) -> None:
    """Subset OAS 3.0 validator covering every construct used by openapi.yaml."""
    if "$ref" in schema:
        testcase.assertEqual(set(schema), {"$ref"}, f"unexpected $ref siblings at {path}")
        target: Any = spec
        for part in schema["$ref"][2:].split("/"):
            target = target[part.replace("~1", "/").replace("~0", "~")]
        assert_oas_instance(testcase, spec, instance, target, path)
        return

    if instance is None:
        testcase.assertTrue(schema.get("nullable", False), f"{path}: null is not allowed by schema")
        return

    if "allOf" in schema:
        # OAS 3.0 nullable composition: type/nullable apply alongside allOf branches.
        remainder = {k: v for k, v in schema.items() if k != "allOf"}
        if remainder:
            assert_oas_instance(testcase, spec, instance, remainder, path)
        for index, branch in enumerate(schema["allOf"]):
            assert_oas_instance(testcase, spec, instance, branch, f"{path}.allOf[{index}]")
        return

    if "enum" in schema:
        allowed = schema["enum"]
        if any(isinstance(item, bool) for item in allowed):
            testcase.assertTrue(
                isinstance(instance, bool) and any(instance is item for item in allowed),
                f"{path}: {instance!r} not in boolean enum {allowed!r}",
            )
        else:
            testcase.assertIn(instance, allowed, f"{path}: {instance!r} not in {allowed!r}")

    kind = schema.get("type")
    if kind == "object":
        testcase.assertIsInstance(instance, dict, f"{path}: expected object, got {type(instance).__name__}")
        for required in schema.get("required") or []:
            testcase.assertIn(required, instance, f"{path}: missing required property '{required}'")
        props = schema.get("properties") or {}
        extra = schema.get("additionalProperties", True)
        for key, value in instance.items():
            if key in props:
                assert_oas_instance(testcase, spec, value, props[key], f"{path}.{key}")
            elif extra is False:
                testcase.fail(f"{path}: unsupported property '{key}'")
            elif isinstance(extra, Mapping):
                assert_oas_instance(testcase, spec, value, extra, f"{path}.{key}")
    elif kind == "array":
        testcase.assertIsInstance(instance, list, f"{path}: expected array")
        if "minItems" in schema:
            testcase.assertGreaterEqual(len(instance), schema["minItems"], f"{path}: minItems")
        if "maxItems" in schema:
            testcase.assertLessEqual(len(instance), schema["maxItems"], f"{path}: maxItems")
        if schema.get("uniqueItems"):
            encoded = [json.dumps(item, sort_keys=True) for item in instance]
            testcase.assertEqual(len(encoded), len(set(encoded)), f"{path}: items must be unique")
        if "items" in schema:
            for index, item in enumerate(instance):
                assert_oas_instance(testcase, spec, item, schema["items"], f"{path}[{index}]")
    elif kind == "string":
        testcase.assertIsInstance(instance, str, f"{path}: expected string, got {type(instance).__name__}")
        if "minLength" in schema:
            testcase.assertGreaterEqual(len(instance), schema["minLength"], f"{path}: minLength")
        if "maxLength" in schema:
            testcase.assertLessEqual(len(instance), schema["maxLength"], f"{path}: maxLength")
        if "pattern" in schema:
            testcase.assertIsNotNone(re.search(schema["pattern"], instance), f"{path}: pattern mismatch")
    elif kind == "integer":
        testcase.assertFalse(isinstance(instance, bool), f"{path}: boolean is not an integer")
        testcase.assertIsInstance(instance, int, f"{path}: expected integer, got {instance!r}")
    elif kind == "number":
        testcase.assertFalse(isinstance(instance, bool), f"{path}: boolean is not a number")
        testcase.assertIsInstance(instance, (int, float), f"{path}: expected number")
        testcase.assertTrue(math.isfinite(instance), f"{path}: non-finite number")
    elif kind == "boolean":
        testcase.assertIsInstance(instance, bool, f"{path}: expected boolean")

    if kind in ("integer", "number"):
        if "minimum" in schema:
            testcase.assertGreaterEqual(instance, schema["minimum"], f"{path}: below minimum")
        if "maximum" in schema:
            testcase.assertLessEqual(instance, schema["maximum"], f"{path}: above maximum")


class OpenApiStaticParityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.spec = load_openapi()

    def test_version_is_the_release_everywhere(self) -> None:
        java_source = SERVER_JAVA.read_text(encoding="utf-8")
        constant = re.search(r'STUDIO_VERSION = "([^"]+)"', java_source)
        self.assertIsNotNone(constant, "LocalStudioServer.java has no STUDIO_VERSION constant")
        self.assertEqual(self.spec["info"]["version"], studio.VERSION)
        self.assertEqual(constant.group(1), studio.VERSION)
        self.assertIn('"version", STUDIO_VERSION,', java_source)

    def test_refs_required_properties_and_limits_are_well_formed(self) -> None:
        spec = self.spec
        self.assertEqual(spec["openapi"], "3.0.3")
        self.assertEqual(spec["security"], [])
        self.assertNotIn("securitySchemes", spec["components"])
        self.assertEqual(spec["servers"][0]["url"], "/api/v1")

        def walk(node: Any, pointer: str = "") -> None:
            if isinstance(node, dict):
                if "$ref" in node:
                    self.assertEqual(set(node), {"$ref"}, f"$ref siblings at {pointer}")
                    target: Any = spec
                    self.assertTrue(node["$ref"].startswith("#/"), f"external ref at {pointer}")
                    for part in node["$ref"][2:].split("/"):
                        target = target[part.replace("~1", "/").replace("~0", "~")]
                if (
                    "required" in node
                    and isinstance(node["required"], list)
                    and ("properties" in node or "allOf" in node)
                ):
                    defined = _defined_properties(spec, node)
                    for name in node["required"]:
                        self.assertIn(name, defined, f"{pointer}: required '{name}' is not defined")
                if "nullable" in node:
                    self.assertIn("type", node, f"{pointer}: nullable requires type for OAS 3.0 tooling")
                if isinstance(node.get("maximum"), str) or isinstance(node.get("minimum"), str):
                    self.fail(f"{pointer}: numeric bound parsed as string (use e+150 notation)")
                for key, value in node.items():
                    walk(value, f"{pointer}/{key}")
            elif isinstance(node, list):
                for index, value in enumerate(node):
                    walk(value, f"{pointer}[{index}]")

        walk(spec)
        limit = next(p for p in spec["components"]["parameters"]["Limit"]["schema"].keys() if p)
        self.assertEqual(limit, "type")
        self.assertEqual(spec["components"]["parameters"]["Limit"]["schema"]["default"], DEFAULT_LIMIT)
        self.assertEqual(spec["components"]["parameters"]["Limit"]["schema"]["maximum"], MAX_LIMIT)

    def test_enums_match_python_domain_and_council_exactly(self) -> None:
        schemas = self.spec["components"]["schemas"]
        expectations = {
            "ServerKind": SERVER_KINDS,
            "ServerStatus": SERVER_STATUSES,
            "RunKind": RUN_KINDS,
            "RunStatus": RUN_STATUSES,
            "SubjectKind": SUBJECT_KINDS,
            "MetricDirection": DIRECTIONS,
            "TrustTier": TRUST_TIERS,
            "CouncilMode": COUNCIL_MODES,
            "CouncilVerdict": COUNCIL_VERDICTS,
            "SeatId": SEAT_IDS,
            "SpecialistSeatId": SPECIALIST_SEATS,
            "CouncilVote": _VOTES,
            "ClaimKind": _CLAIM_KINDS,
            "CouncilIntent": INTENTS,
            "PrincipleId": tuple(PRINCIPLES),
            "SolverMethod": ("genetic", "qaoa", "hybrid"),
            "SolutionMethod": ("genetic", "qaoa-statevector-p1", "hybrid-genetic+qaoa"),
        }
        for name, expected in expectations.items():
            with self.subTest(schema=name):
                self.assertEqual(list(schemas[name]["enum"]), list(expected))
        self.assertEqual(
            set(schemas["RubricCriterion"]["properties"]["id"]["enum"]),
            {item["id"] for item in RUBRIC},
        )
        self.assertEqual(
            schemas["CouncilTranscript"]["properties"]["schemaVersion"]["enum"],
            [TRANSCRIPT_SCHEMA_VERSION],
        )

    def test_strict_input_schemas_match_domain_field_lists(self) -> None:
        schemas = self.spec["components"]["schemas"]
        cases = (
            ("ServerInstanceInput", SERVER_INPUT_FIELDS, {"kind", "displayName", "baseUrl"}),
            ("ServiceRunInput", RUN_INPUT_FIELDS, {"runKind", "status", "durationMs", "workVerified"}),
            (
                "ModelScoreInput",
                SCORE_INPUT_FIELDS,
                {
                    "subjectKind",
                    "subjectId",
                    "taskName",
                    "metricName",
                    "metricValue",
                    "direction",
                    "trustTier",
                    "backend",
                    "configSha256",
                    "evidence",
                },
            ),
        )
        for name, allowed, required in cases:
            with self.subTest(schema=name):
                schema = schemas[name]
                self.assertIs(schema["additionalProperties"], False)
                self.assertEqual(set(schema["properties"]), set(allowed))
                self.assertEqual(set(schema["required"]), required)
                for field, prop in schema["properties"].items():
                    lowered = re.sub(r"(?<=a-z)(?=[A-Z])", "_", field).lower()
                    self.assertNotIn(lowered, {"api_key", "token", "secret", "password", "authorization"})

    def test_openapi_paths_cover_all_java_routes_without_orphans(self) -> None:
        java_source = SERVER_JAVA.read_text(encoding="utf-8")
        literal_routes = set(re.findall(r'"(/api/v1/[a-z/_-]+)"\.equals\(path\)', java_source)) | set(
            re.findall(r'sub\.equals\("(/[a-z/_-]+)"\)', java_source)
        )
        literal_routes |= {"/servers/{serverKey}", "/council/sessions/{sessionId}"}
        normalized = {route[len("/api/v1") :] if route.startswith("/api/v1") else route for route in literal_routes}
        self.assertEqual(set(self.spec["paths"]), normalized)
        for path, item in self.spec["paths"].items():
            for method, operation in item.items():
                if method == "parameters":
                    continue
                self.assertIn(method, {"get", "post", "put"})
                self.assertIn("operationId", operation)
                self.assertTrue(operation.get("responses"), f"{method} {path} has no responses")
                for status, response in operation["responses"].items():
                    if "$ref" in response:
                        continue
                    self.assertIn("content", response, f"{method} {path} {status} lacks schema content")

    def test_vendored_swagger_ui_hashes_csp_compatibility_and_no_inline_code(self) -> None:
        provenance = json.loads((SWAGGER_DIR / "vendor/PROVENANCE.json").read_text(encoding="utf-8"))
        self.assertEqual(provenance["version"], "5.36.0")
        for name, digest in provenance["filesUnmodifiedFromTarball"].items():
            payload = (SWAGGER_DIR / "vendor" / name).read_bytes()
            self.assertLessEqual(len(payload), 2_500_000, f"{name} exceeds static server cap")
            self.assertEqual(hashlib.sha256(payload).hexdigest(), digest, name)
        html = (SWAGGER_DIR / "index.html").read_text(encoding="utf-8")
        self.assertIsNone(re.search(r"<script(?![^>]*\bsrc=)[^>]*>", html, re.I), "inline <script> breaks CSP")
        self.assertNotIn("<style", html.lower())
        self.assertNotRegex(html, r"\son[a-z]+\s*=")
        self.assertNotIn("http://", html)
        self.assertNotIn("https://", html)
        init_js = (SWAGGER_DIR / "assets/swagger-init.js").read_text(encoding="utf-8")
        self.assertIn('url: "/openapi.yaml"', init_js)
        self.assertIn('layout: "BaseLayout"', init_js)
        self.assertIn("queryConfigEnabled: false", init_js)
        self.assertIn("validatorUrl: null", init_js)
        self.assertIn("target.origin !== window.location.origin", init_js)


@unittest.skipUnless(
    shutil.which("javac") and shutil.which("java"), "A JDK is required for live OpenAPI contract tests"
)
class OpenApiLiveContractTests(StudioServerHarness, unittest.TestCase):
    """Exercises the real Java server + Python bridge + SQLite WAL ledger via HTTP."""

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.spec = load_openapi()
        cls.observed: set[tuple[str, str, str]] = set()

    def assert_contract(
        self,
        method: str,
        path: str,
        expected_status: int,
        *,
        payload: Any = None,
        headers: dict | None = None,
        raw_body: bytes | None = None,
    ) -> Any:
        status, response_headers, body = self.request(method, path, payload=payload, headers=headers, raw_body=raw_body)
        raw_path = path.split("?", 1)[0]
        api_sub = raw_path[len("/api/v1") :] if raw_path.startswith("/api/v1") else None
        template = None
        if api_sub is not None:
            if api_sub in self.spec["paths"]:
                template = api_sub
            else:
                for candidate in self.spec["paths"]:
                    pattern = "^" + re.sub(r"\{[^}]+\}", r"[^/]+", candidate) + "$"
                    if re.match(pattern, api_sub):
                        template = candidate
                        break
        self.assertEqual(
            status,
            expected_status,
            f"{method} {path} -> {status} (wanted {expected_status}): {body[:400]!r}",
        )
        self.assertEqual(response_headers.get("X-Content-Type-Options"), "nosniff")
        parsed = json.loads(body)
        if template is not None:
            operation = self.spec["paths"][template][method.lower()]
            response_spec = operation["responses"].get(str(status))
            if response_spec is not None:
                if "$ref" in response_spec:
                    target: Any = self.spec
                    for part in response_spec["$ref"][2:].split("/"):
                        target = target[part]
                    response_spec = target
                schema = response_spec["content"]["application/json"]["schema"]
                assert_oas_instance(self, self.spec, parsed, schema, f"{method} {template} {status}")
                type(self).observed.add((method.upper(), template, str(status)))
        self.assertNotIn(b"test-secret-must-never-be-returned", body)
        return parsed

    def test_swagger_ui_and_openapi_are_served_same_origin_under_strict_csp(self) -> None:
        for route in ("/docs", "/docs/", "/swagger/index.html"):
            status, headers, body = self.get(route)
            self.assertEqual(status, 200, route)
            csp = headers.get("Content-Security-Policy", "")
            self.assertIn("script-src 'self'", csp)
            self.assertIn("default-src 'self'", csp)
            self.assertNotIn("unsafe-inline", csp)
            self.assertNotIn("unsafe-eval", csp)
            self.assertIn(b'id="swagger-ui"', body)
            self.assertIn(b"/swagger/assets/swagger-init.js", body)
        for asset, content_type in (
            ("/swagger/vendor/swagger-ui.css", "text/css"),
            ("/swagger/vendor/swagger-ui-bundle.js", "text/javascript"),
            ("/swagger/assets/swagger-init.js", "text/javascript"),
            ("/swagger/assets/docs.css", "text/css"),
        ):
            status, headers, body = self.get(asset)
            self.assertEqual(status, 200, asset)
            self.assertTrue(headers.get("Content-Type", "").startswith(content_type), asset)
            self.assertGreater(len(body), 100)
        status, headers, body = self.get("/openapi.yaml")
        self.assertEqual(status, 200)
        self.assertTrue(headers.get("Content-Type", "").startswith("text/yaml"))
        self.assertEqual(load_openapi_text(body.decode("utf-8"))["paths"].keys(), self.spec["paths"].keys())

    def test_servers_runs_health_scores_and_solves_live_contract(self) -> None:
        stats = self.assert_contract("GET", "/api/v1/ledger", 200)
        self.assertEqual(stats["journalMode"], "wal")
        self.assertTrue(all(value >= 0 for value in stats["counts"].values()))
        self.assertEqual(stats["seatIds"], list(SEAT_IDS))

        created = self.assert_contract(
            "PUT",
            "/api/v1/servers/contract-workbench",
            201,
            payload={
                "kind": "local_workbench",
                "displayName": "Loopback Studio workbench",
                "baseUrl": self.base_url,
                "status": "online",
                "executionAllowed": False,
            },
        )
        self.assertTrue(created["created"])
        self.assertFalse(created["executionAllowed"])
        updated = self.assert_contract(
            "POST",
            "/api/v1/servers",
            200,
            payload={
                "serverKey": "contract-workbench",
                "kind": "local_workbench",
                "displayName": "Loopback Studio workbench",
                "baseUrl": self.base_url,
                "version": "0.2.0",
                "status": "online",
            },
        )
        self.assertFalse(updated["created"])
        self.assertIn(
            "contract-workbench",
            {item["serverKey"] for item in self.assert_contract("GET", "/api/v1/servers", 200)},
        )

        self.assert_contract(
            "POST",
            "/api/v1/servers",
            422,
            payload={
                "serverKey": "insecure-remote",
                "kind": "external",
                "displayName": "Plain HTTP remote",
                "baseUrl": "http://example.com",
            },
        )
        self.assert_contract(
            "POST",
            "/api/v1/servers",
            422,
            payload={
                "serverKey": "gate-bypass",
                "kind": "upstream_runner",
                "displayName": "Claims execution",
                "baseUrl": "https://runner.example.com",
                "executionAllowed": True,
            },
        )
        self.assert_contract(
            "PUT",
            "/api/v1/servers/contract-workbench",
            400,
            payload={
                "serverKey": "different-key",
                "kind": "local_workbench",
                "displayName": "Mismatch",
                "baseUrl": self.base_url,
            },
        )
        secret = "sk-contract-abcdefghijklmnopqrstuvwxyz123456"
        rejected = self.assert_contract(
            "POST",
            "/api/v1/servers",
            400,
            payload={
                "serverKey": "leaky",
                "kind": "external",
                "displayName": "Secret",
                "baseUrl": "https://example.com",
                "notes": secret,
            },
        )
        self.assertEqual(rejected["code"], "credential_rejected")
        self.assertNotIn(secret, json.dumps(rejected))
        header_rejected = self.assert_contract(
            "GET",
            "/api/v1/ledger",
            400,
            headers={"X-Api-Key": secret},
        )
        self.assertNotIn(secret, json.dumps(header_rejected))

        run_payload = {
            "serverKey": "contract-workbench",
            "runKind": "health_check",
            "status": "ok",
            "httpStatus": 200,
            "durationMs": 7,
            "latencyBudgetMs": 100,
            "workVerified": True,
            "executionAllowed": False,
            "limiter": "Single loopback readiness check; Python startup included, not a load test.",
        }
        run = self.assert_contract(
            "POST",
            "/api/v1/runs",
            201,
            payload=run_payload,
            headers={"Idempotency-Key": "contract:health:0001"},
        )
        self.assertTrue(run["withinBudget"])
        self.assertFalse(run["idempotentReplay"])
        replay = self.assert_contract(
            "POST",
            "/api/v1/runs",
            200,
            payload=run_payload,
            headers={"Idempotency-Key": "contract:health:0001"},
        )
        self.assertTrue(replay["idempotentReplay"])
        self.assertEqual(replay["id"], run["id"])
        conflict = self.assert_contract(
            "POST",
            "/api/v1/runs",
            409,
            payload={**run_payload, "durationMs": 9},
            headers={"Idempotency-Key": "contract:health:0001"},
        )
        self.assertEqual(conflict["code"], "idempotency_conflict")
        for bad_run in (
            {**run_payload, "idempotencyKey": "contract:bad:unverified", "workVerified": False},
            {
                **run_payload,
                "idempotencyKey": "contract:bad:exec",
                "candidateCodeExecuted": True,
                "executionAllowed": True,
            },
            {**run_payload, "idempotencyKey": "contract:bad:qpu", "quantumHardwareUsed": True},
            {**run_payload, "idempotencyKey": "contract:bad:server", "serverKey": "missing-server"},
            {**run_payload, "idempotencyKey": "contract:bad:error", "status": "error", "workVerified": False},
        ):
            self.assert_contract("POST", "/api/v1/runs", 422, payload=bad_run)

        runs = self.assert_contract(
            "GET", "/api/v1/runs?serverKey=contract-workbench&runKind=health_check&status=ok&limit=10", 200
        )
        self.assertEqual(len(runs), 1)
        health = self.assert_contract("GET", "/api/v1/health?serverKey=contract-workbench", 200)
        self.assertEqual(health["runs"], 1)
        self.assertEqual(health["latencyMs"], {"min": 7, "mean": 7.0, "max": 7, "withinBudget": 1, "overBudget": 0})
        detail = self.assert_contract("GET", "/api/v1/servers/contract-workbench", 200)
        self.assertEqual(len(detail["recentRuns"]), 1)
        self.assertEqual(detail["health"]["runs"], 1)
        self.assert_contract("GET", "/api/v1/servers/missing-server", 404)

        # Scores: verified exact baseline, unverified simulator, and non-rankable claim.
        config_sha = "c" * 64
        exact = self.assert_contract(
            "POST",
            "/api/v1/scores",
            201,
            payload={
                "idempotencyKey": "contract:score:exact:01",
                "runId": run["id"],
                "subjectKind": "baseline",
                "subjectId": "exact-classical",
                "taskName": "interval_scheduling_qaoa",
                "metricName": "objective",
                "metricValue": 23.0,
                "direction": "maximize",
                "trustTier": "exact_classical",
                "exactReference": 23.0,
                "evaluations": 256,
                "backend": "python-stdlib-exhaustive",
                "configSha256": config_sha,
                "limiter": "Exhaustive 2^8 enumeration on this fixed instance only.",
                "evidence": "Live contract fixture over enumerated 8-bit assignments.",
            },
        )
        self.assertTrue(exact["verified"])
        self.assertEqual(exact["optimalityGap"], 0.0)
        claim = self.assert_contract(
            "POST",
            "/api/v1/scores",
            201,
            payload={
                "subjectKind": "candidate",
                "subjectId": "candidate-demo",
                "taskName": "interval_scheduling_qaoa",
                "metricName": "objective",
                "metricValue": 9999.0,
                "direction": "maximize",
                "trustTier": "untrusted_candidate_claim",
                "candidateSha256": "d" * 64,
                "backend": "candidate-self-report",
                "configSha256": config_sha,
                "limiter": "Unverified candidate claim; must never enter rankings.",
                "evidence": "Live contract quarantine fixture.",
            },
            headers={"Idempotency-Key": "contract:score:claim:01"},
        )
        self.assertFalse(claim["rankable"])
        self.assert_contract(
            "POST",
            "/api/v1/scores",
            422,
            payload={
                "idempotencyKey": "contract:score:rescore:01",
                "subjectKind": "candidate",
                "subjectId": "candidate-demo",
                "taskName": "interval_scheduling_qaoa",
                "metricName": "objective",
                "metricValue": 23.0,
                "direction": "maximize",
                "trustTier": "trusted_rescore",
                "candidateSha256": "d" * 64,
                "scorerSha256": "e" * 64,
                "backend": "unapproved-scorer",
                "configSha256": config_sha,
                "evidence": "Must be refused on local boundary until trusted scorer is approved.",
            },
        )

        # Real declarative QAOA solve recorded atomically as run + 3 distinct score rows.
        solved = self.assert_contract(
            "POST",
            "/api/v1/solves",
            201,
            payload={"taskName": "interval_scheduling_qaoa", "record": True},
        )
        self.assertEqual(solved["solve"]["solution"]["bitstring"], "01010101")
        self.assertEqual(solved["solve"]["solution"]["objective"], 23.0)
        self.assertEqual(solved["solve"]["solution"]["exact_objective"], 23.0)
        self.assertLess(solved["solve"]["solution"]["qaoa_expected_objective"], 23.0)
        self.assertFalse(solved["executionAllowed"])
        self.assertFalse(solved["candidateCodeExecuted"])
        self.assertFalse(solved["quantumHardwareUsed"])
        recorded = {(row["trustTier"], row["metricName"]): row for row in solved["ledger"]["scores"]}
        self.assertEqual(
            set(recorded),
            {
                ("local_simulator", "objective"),
                ("local_simulator", "qaoa_expected_objective"),
                ("exact_classical", "objective"),
            },
        )
        unrecorded = self.assert_contract(
            "POST",
            "/api/v1/solves",
            200,
            payload={"taskName": "interval_scheduling_qaoa", "record": False},
        )
        self.assertIsNone(unrecorded["ledger"])
        self.assert_contract("POST", "/api/v1/solves", 404, payload={"taskName": "does_not_exist"})
        self.assert_contract("POST", "/api/v1/solves", 400, payload={"taskName": "../escape"})
        self.assert_contract("POST", "/api/v1/solves", 400, payload={"taskName": "sonar_fusion"})

        before_summary = self.assert_contract("GET", "/api/v1/scores/summary?taskName=interval_scheduling_qaoa", 200)[
            "totalScores"
        ]
        rankings = self.assert_contract(
            "GET",
            "/api/v1/scores/rankings?taskName=interval_scheduling_qaoa&metricName=objective",
            200,
        )
        tiers = {group["trustTier"]: group for group in rankings["rankings"]}
        self.assertEqual(set(tiers), {"exact_classical", "local_simulator"})
        self.assertEqual(tiers["exact_classical"]["items"][0]["rank"], 1)
        self.assertEqual(tiers["exact_classical"]["items"][0]["metricValue"], 23.0)
        self.assertTrue(all(item["metricValue"] == 23.0 for item in tiers["local_simulator"]["items"]))
        self.assertEqual(rankings["excludedNonRankable"][0]["trustTier"], "untrusted_candidate_claim")
        self.assertGreaterEqual(rankings["excludedNonRankable"][0]["count"], 1)
        sim_only = self.assert_contract(
            "GET",
            "/api/v1/scores/rankings?taskName=interval_scheduling_qaoa&metricName=objective&trustTier=local_simulator&limit=5",
            200,
        )
        self.assertEqual([g["trustTier"] for g in sim_only["rankings"]], ["local_simulator"])
        scores_list = self.assert_contract(
            "GET",
            "/api/v1/scores?taskName=interval_scheduling_qaoa&trustTier=exact_classical&limit=20",
            200,
        )
        self.assertTrue(all(row["trustTier"] == "exact_classical" for row in scores_list))
        summary = self.assert_contract("GET", "/api/v1/scores/summary?taskName=interval_scheduling_qaoa", 200)
        self.assertGreaterEqual(summary["totalScores"], before_summary)

    def test_council_deliberation_prompt_pack_ingest_and_gate_protection_live(self) -> None:
        deliberated = self.assert_contract(
            "POST",
            "/api/v1/council/deliberations",
            200,
            payload={
                "taskName": "interval_scheduling_qaoa",
                "intent": "local_solve",
                "solve": True,
                "record": True,
            },
        )
        transcript = deliberated["transcript"]
        self.assertEqual(transcript["synthesis"]["verdict"], "approve_local")
        self.assertTrue(deliberated["consensusIsAdvisory"])
        self.assertFalse(deliberated["executionAllowed"])
        session_id = deliberated["ledger"]["session"]["id"]

        vetoed = self.assert_contract(
            "POST",
            "/api/v1/council/deliberations",
            200,
            payload={"taskName": "interval_scheduling_qaoa", "intent": "candidate_execution"},
        )
        self.assertEqual(vetoed["transcript"]["synthesis"]["verdict"], "blocked")
        self.assertIn("critic", vetoed["transcript"]["synthesis"]["vetoedBy"])
        self.assertIsNone(vetoed["ledger"])

        arch = self.assert_contract(
            "POST",
            "/api/v1/council/deliberations",
            200,
            payload={"intent": "architecture_review"},
        )
        arch_votes = {p["seat"]: p["vote"] for p in arch["transcript"]["positions"]}
        self.assertEqual(arch_votes["explorer"], "abstain")
        self.assertEqual(arch_votes["scientist"], "abstain")

        pack = self.assert_contract(
            "POST",
            "/api/v1/council/prompt-packs",
            200,
            payload={"taskName": "interval_scheduling_qaoa", "intent": "prompt_pack"},
        )
        self.assertFalse(pack["apiKeyRequired"])
        self.assertFalse(pack["providerCallsMade"])
        self.assertIn(transcript["task"]["taskYamlSha256"], pack["markdown"])

        model_transcript = copy.deepcopy(transcript)
        model_transcript["mode"] = "single_model_transcript"
        ingested = self.assert_contract(
            "POST",
            "/api/v1/council/transcripts",
            201,
            payload=model_transcript,
            headers={"Idempotency-Key": "contract:council:ingest:01"},
        )
        self.assertTrue(ingested["accepted"])
        self.assertFalse(ingested["executionAllowed"])
        replay = self.assert_contract(
            "POST",
            "/api/v1/council/transcripts",
            200,
            payload=model_transcript,
            headers={"Idempotency-Key": "contract:council:ingest:01"},
        )
        self.assertTrue(replay["session"]["idempotentReplay"])

        escalated = copy.deepcopy(model_transcript)
        escalated["safety"]["executionAllowed"] = True
        escalated["synthesis"]["verdict"] = "approve_local"
        blocked = self.assert_contract("POST", "/api/v1/council/transcripts", 422, payload=escalated)
        self.assertEqual(blocked["code"], "domain_invariant_violation")

        ungrounded = copy.deepcopy(model_transcript)
        ungrounded["positions"][0]["claims"][0]["evidence"] = ["fabricated.evidence.key"]
        self.assert_contract("POST", "/api/v1/council/transcripts", 422, payload=ungrounded)

        wrong_digest = copy.deepcopy(model_transcript)
        wrong_digest["task"]["taskYamlSha256"] = "0" * 64
        self.assert_contract("POST", "/api/v1/council/transcripts", 422, payload=wrong_digest)

        secret = "sk-council-zyxwvutsrqponmlkjihgfedcba987654"
        leaky = copy.deepcopy(model_transcript)
        leaky["positions"][0]["summary"] = secret
        rejected = self.assert_contract("POST", "/api/v1/council/transcripts", 400, payload=leaky)
        self.assertNotIn(secret, json.dumps(rejected))

        sessions = self.assert_contract(
            "GET", "/api/v1/council/sessions?taskName=interval_scheduling_qaoa&limit=10", 200
        )
        self.assertGreaterEqual(len(sessions), 2)
        self.assertTrue(all("transcript" not in item for item in sessions))
        fetched = self.assert_contract("GET", f"/api/v1/council/sessions/{session_id}", 200)
        self.assertEqual(fetched["transcript"]["synthesis"]["verdict"], "approve_local")
        self.assert_contract("GET", "/api/v1/council/sessions/00000000-0000-0000-0000-000000000000", 404)
        self.assert_contract("POST", "/api/v1/council/deliberations", 404, payload={"taskName": "missing_task"})

        # Existing endpoints also conform to their full schemas.
        self.assert_contract("GET", "/api/v1/status", 200)
        self.assert_contract("GET", "/api/v1/readiness", 200)
        self.assert_contract("GET", "/api/v1/catalog", 200)
        self.assert_contract("POST", "/api/v1/tasks/validate", 200, payload={"name": "interval_scheduling_qaoa"})
        self.assert_contract("POST", "/api/v1/tasks/validate", 404, payload={"name": "missing_task"})
        self.assert_contract(
            "POST",
            "/api/v1/requests/preview",
            200,
            payload={
                "objective": "Maximize reward.",
                "taskContract": "Keep signature.",
                "protectedCode": "def f():\n    return 1\n",
                "evaluator": "deterministic",
                "context": "Keep seed 23.\n\nKeep seed 23.",
            },
        )
        self.assert_contract(
            "POST",
            "/api/v1/evaluations",
            423,
            payload={
                "taskName": "interval_scheduling_qaoa",
                "taskContract": "Keep signature.",
                "program": "def choose_jobs(jobs): return []",
                "evaluator": "protected",
            },
        )

    def test_http_errors_limits_and_media_types_match_contract(self) -> None:
        self.assert_contract("GET", "/api/v1/runs?limit=0", 400)
        self.assert_contract("GET", "/api/v1/runs?limit=201", 400)
        self.assert_contract("GET", "/api/v1/runs?limit=5&limit=6", 400)
        self.assert_contract("GET", "/api/v1/runs?unknown=1", 400)
        self.assert_contract("GET", "/api/v1/scores/rankings", 400)
        self.assert_contract("GET", "/api/v1/scores?trustTier=verified", 400)
        self.assert_contract("POST", "/api/v1/runs", 400, payload={"runKind": "solve"})
        self.assert_contract(
            "POST",
            "/api/v1/runs",
            400,
            payload={
                "idempotencyKey": "contract:mismatch:0001",
                "runKind": "health_check",
                "status": "blocked",
                "durationMs": 1,
                "workVerified": False,
            },
            headers={"Idempotency-Key": "contract:mismatch:other"},
        )
        status, headers, body = self.request(
            "POST", "/api/v1/runs", raw_body=b"{}", headers={"Content-Type": "text/plain"}
        )
        self.assertEqual(status, 415)
        self.assertIn("error", json.loads(body))
        status, headers, body = self.request("DELETE", "/api/v1/scores")
        self.assertEqual(status, 405)
        self.assertEqual(json.loads(body)["code"], "method_not_allowed")
        self.assertIn("GET", headers.get("Allow", ""))
        status, _, body = self.get("/api/v1/not-a-route")
        self.assertEqual(status, 404)
        self.assertIn("error", json.loads(body))


if __name__ == "__main__":
    unittest.main()
