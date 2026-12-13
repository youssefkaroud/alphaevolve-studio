"""Offline parity checks between the Spring Boot sidecar and the canonical ledger.

Maven Central is unreachable from some sandboxes, so these tests run in the
standard Python unittest pass (no Maven download) and verify that:
- Java wire/DDL enums and TrustTier flags match studio_ledger.domain;
- identifier regexes and bounds match;
- Flyway V1 preserves the SQLite schema contract (tables, columns, nullability,
  defaults, FKs, enum CHECKs, indexes, ranking view) and its CHECK/FK/view logic
  actually executes in SQLite;
- every JPA @Column(length=n) matches V1 VARCHAR(n) with no unmapped columns;
- request DTO components match *_INPUT_FIELDS in order;
- configuration is fail-closed and carries no real credentials;
- every Java source parses cleanly under javac's real parser (JavacTask.parse).

Full Spring Boot compilation and MockMvc/Flyway/Hibernate-validate integration
tests run in the `score-service` GitHub Actions job (mvn -B verify).
"""

from __future__ import annotations

import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
import uuid
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from studio_ledger import domain  # noqa: E402

SERVICE = ROOT / "services/score-service"
JAVA_ROOT = SERVICE / "src/main/java/org/alphaevolve/studio/scores"
DOMAIN_DIR = JAVA_ROOT / "domain"
V1_SQL = SERVICE / "src/main/resources/db/migration/V1__studio_score_ledger.sql"
SQLITE_SQL = ROOT / "studio_ledger/schema.sql"

SHA_A = "a" * 64
SHA_B = "b" * 64
ZERO_UUID = str(uuid.UUID(int=0))


def _strip_java_comments(text: str) -> str:
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.DOTALL)
    return re.sub(r"//[^\n]*", "", text)


def _split_top_level(text: str, delimiter: str = ",", *, generics: bool = False) -> list[str]:
    parts: list[str] = []
    depth = 0
    angle_depth = 0
    quote: str | None = None
    start = 0
    for index, ch in enumerate(text):
        if quote:
            if ch == quote:
                quote = None
            continue
        if ch in ("'", '"'):
            quote = ch
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        elif generics and ch == "<":
            angle_depth += 1
        elif generics and ch == ">" and angle_depth:
            angle_depth -= 1
        elif ch == delimiter and depth == 0 and angle_depth == 0:
            parts.append(text[start:index].strip())
            start = index + 1
    tail = text[start:].strip()
    if tail:
        parts.append(tail)
    return parts


def _parse_tables(sql: str) -> dict[str, dict]:
    tables: dict[str, dict] = {}
    for match in re.finditer(r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?(\w+)\s*\(", sql, re.IGNORECASE):
        name = match.group(1)
        start = match.end()
        depth = 1
        quote = None
        end = start
        while end < len(sql) and depth:
            ch = sql[end]
            if quote:
                if ch == quote:
                    quote = None
            elif ch == "'":
                quote = ch
            elif ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
            end += 1
        body = sql[start : end - 1]
        columns: dict[str, str] = {}
        table_checks: list[str] = []
        for item in _split_top_level(body):
            normalized = re.sub(r"\s+", " ", item).strip()
            if normalized.upper().startswith("CHECK"):
                table_checks.append(normalized)
            else:
                col_name = normalized.split(" ", 1)[0]
                columns[col_name] = normalized
        tables[name] = {"columns": columns, "checks": table_checks}
    return tables


def _parse_indexes(sql: str) -> dict[str, str]:
    indexes: dict[str, str] = {}
    for match in re.finditer(
        r"CREATE\s+INDEX\s+(?:IF\s+NOT\s+EXISTS\s+)?(\w+)\s+ON\s+(\w+)\s*\(([^)]+)\)",
        sql,
        re.IGNORECASE,
    ):
        cols = re.sub(r"\s+", " ", match.group(3)).strip().upper()
        indexes[match.group(1)] = f"{match.group(2)}({cols})"
    return indexes


def _normalize_default(fragment: str) -> str | None:
    match = re.search(r"\bDEFAULT\s+([A-Za-z0-9_-]+)", fragment, re.IGNORECASE)
    if not match:
        return None
    value = match.group(1).upper()
    return {"0": "FALSE", "1": "TRUE"}.get(value, value)


def _enum_check(fragment: str) -> tuple[str, ...] | None:
    match = re.search(r"\bIN\s*\(([^)]+)\)", fragment, re.IGNORECASE)
    if not match:
        return None
    values = tuple(re.findall(r"'([^']+)'", match.group(1)))
    return values or None


def _snake(name: str) -> str:
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", name).lower()


def _canon_check(text: str) -> str:
    return re.sub(r"\s+", " ", text).upper().replace("= 0", "= FALSE")


def _canon_view(text: str) -> str:
    return re.sub(r"\s+", " ", text.replace("IF NOT EXISTS ", "").replace("-1.0e150", "-1e150")).strip()


class ScoreServiceParityTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.v1_text = V1_SQL.read_text(encoding="utf-8")
        cls.sqlite_text = SQLITE_SQL.read_text(encoding="utf-8")

    def test_java_enums_and_trust_tier_rules_match_domain(self) -> None:
        expected = {
            "ServerKind": domain.SERVER_KINDS,
            "ServerStatus": domain.SERVER_STATUSES,
            "RunKind": domain.RUN_KINDS,
            "RunStatus": domain.RUN_STATUSES,
            "SubjectKind": domain.SUBJECT_KINDS,
            "MetricDirection": domain.DIRECTIONS,
            "CouncilMode": domain.COUNCIL_MODES,
            "CouncilVerdict": domain.COUNCIL_VERDICTS,
            "SeatId": domain.SEAT_IDS,
            "TrustTier": domain.TRUST_TIERS,
        }
        for enum_name, values in expected.items():
            with self.subTest(enum=enum_name):
                raw = _strip_java_comments((DOMAIN_DIR / f"{enum_name}.java").read_text(encoding="utf-8"))
                body = re.search(rf"public enum {enum_name}\s*\{{(.*)\}}", raw, re.DOTALL)
                self.assertIsNotNone(body, enum_name)
                constant_block = _split_top_level(body.group(1), delimiter=";")[0]
                entries = _split_top_level(constant_block.strip())
                if enum_name != "TrustTier":
                    self.assertEqual([entry.strip() for entry in entries], list(values))
                    continue
                names: list[str] = []
                for entry in entries:
                    tier_match = re.match(
                        r'^(\w+)\(\s*(true|false)\s*,\s*(true|false)\s*,\s*(true|false)\s*,\s*(true|false)\s*,\s*"([^"]+)"\s*\)$',
                        re.sub(r"\s+", " ", entry).strip(),
                    )
                    self.assertIsNotNone(tier_match, f"Unparsed TrustTier entry: {entry}")
                    name = tier_match.group(1)
                    names.append(name)
                    rules = domain.TRUST_TIER_RULES[name]
                    self.assertEqual(tier_match.group(2) == "true", rules["verified"])
                    self.assertEqual(tier_match.group(3) == "true", rules["rankable"])
                    self.assertEqual(tier_match.group(4) == "true", rules["allowsCandidateExecution"])
                    self.assertEqual(tier_match.group(5) == "true", rules["requiresScorerHash"])
                    self.assertEqual(tier_match.group(6), rules["description"])
                self.assertEqual(names, list(domain.TRUST_TIERS))

    def test_identifier_regexes_and_limits_match_domain(self) -> None:
        guard = (DOMAIN_DIR / "PayloadGuard.java").read_text(encoding="utf-8")
        constants: dict[str, str] = {}
        for match in re.finditer(
            r'public static final String (\w+_REGEX)\s*=\s*((?:"(?:[^"\\]|\\.)*"\s*\+?\s*)+);',
            guard,
        ):
            constants[match.group(1)] = "".join(re.findall(r'"((?:[^"\\]|\\.)*)"', match.group(2)))
        pairs = {
            "SLUG_REGEX": domain._SLUG_RE,
            "TASK_REGEX": domain._TASK_RE,
            "METRIC_REGEX": domain._METRIC_RE,
            "IDEMPOTENCY_REGEX": domain._IDEMPOTENCY_RE,
            "SHA256_REGEX": domain._SHA256_RE,
            "UUID_REGEX": domain._UUID_RE,
            "ERROR_CODE_REGEX": domain._CODE_RE,
        }
        self.assertEqual(set(constants), set(pairs))
        for name, py_pattern in pairs.items():
            with self.subTest(regex=name):
                self.assertEqual(constants[name].removeprefix("^").removesuffix("$"), py_pattern.pattern)

        for bad_key in ["short", " leading:space:0001", "has space:0001", "a" * 129]:
            self.assertIsNone(re.fullmatch(constants["IDEMPOTENCY_REGEX"], bad_key))
            with self.assertRaises(domain.LedgerError):
                domain.idempotency_key(bad_key)
        self.assertIsNotNone(re.fullmatch(constants["IDEMPOTENCY_REGEX"], "postman:health:0001"))

        max_score = re.search(r"MAX_ABS_SCORE\s*=\s*([0-9.eE+-]+)\s*;", guard)
        self.assertIsNotNone(max_score)
        self.assertEqual(float(max_score.group(1)), domain.MAX_ABS_SCORE)
        guard_numbers = re.sub(r"(?<=\d)_(?=\d)", "", guard)
        self.assertIn(f"MAX_DURATION_MS = {domain.MAX_DURATION_MS}L", guard_numbers)
        self.assertIn(f"MAX_COUNT = {domain.MAX_EVALUATIONS}L", guard_numbers)
        self.assertIn('Set.of("127.0.0.1", "localhost", "::1")', guard)
        for host in domain.LOOPBACK_HOSTS:
            self.assertIn(f'"{host}"', guard)
        for key in domain._FORBIDDEN_KEYS:
            self.assertIn(f'"{key}"', guard)

        query_guard = (JAVA_ROOT / "web/QueryGuard.java").read_text(encoding="utf-8")
        self.assertIn(f"DEFAULT_LIMIT = {domain.DEFAULT_LIMIT}", query_guard)
        self.assertIn(f"MAX_LIMIT = {domain.MAX_LIMIT}", query_guard)
        boundary = (JAVA_ROOT / "config/ScoreBoundaryProperties.java").read_text(encoding="utf-8")
        boundary_numbers = re.sub(r"(?<=\d)_(?=\d)", "", boundary)
        self.assertIn(f"maxTranscriptBytes = {domain.MAX_TRANSCRIPT_BYTES}", boundary_numbers)
        self.assertIn("boundary == Boundary.TRUSTED && trustedScorerReady && isolationIntegrationPassed", boundary)

    def test_flyway_v1_preserves_sqlite_table_contract(self) -> None:
        v1_tables = _parse_tables(self.v1_text)
        sqlite_tables = _parse_tables(self.sqlite_text)
        self.assertEqual(list(v1_tables), list(sqlite_tables))

        for table, sqlite_spec in sqlite_tables.items():
            with self.subTest(table=table):
                v1_spec = v1_tables[table]
                self.assertEqual(list(v1_spec["columns"]), list(sqlite_spec["columns"]))
                for column, sqlite_def in sqlite_spec["columns"].items():
                    v1_def = v1_spec["columns"][column]
                    self.assertEqual("NOT NULL" in v1_def.upper(), "NOT NULL" in sqlite_def.upper(), column)
                    self.assertEqual("PRIMARY KEY" in v1_def.upper(), "PRIMARY KEY" in sqlite_def.upper(), column)
                    self.assertEqual("UNIQUE" in v1_def.upper(), "UNIQUE" in sqlite_def.upper(), column)
                    self.assertEqual(_normalize_default(v1_def), _normalize_default(sqlite_def), column)
                    self.assertEqual(_enum_check(v1_def), _enum_check(sqlite_def), column)
                    fk_sqlite = re.search(
                        r"REFERENCES\s+(\w+)\((\w+)\)\s+ON DELETE SET NULL", sqlite_def, re.IGNORECASE
                    )
                    fk_v1 = re.search(r"REFERENCES\s+(\w+)\((\w+)\)\s+ON DELETE SET NULL", v1_def, re.IGNORECASE)
                    self.assertEqual(fk_v1.groups() if fk_v1 else None, fk_sqlite.groups() if fk_sqlite else None)
                    if "quantum_hardware_used" == column:
                        self.assertRegex(v1_def.upper(), r"CHECK\s*\(QUANTUM_HARDWARE_USED\s*=\s*FALSE\)")
                    if column in {"evaluations", "sample_count"}:
                        self.assertIn(str(domain.MAX_EVALUATIONS), v1_def)
                self.assertEqual(len(v1_spec["checks"]), len(sqlite_spec["checks"]))
                for v1_check, sqlite_check in zip(v1_spec["checks"], sqlite_spec["checks"]):
                    self.assertEqual(_canon_check(v1_check), _canon_check(sqlite_check))

        self.assertEqual(_parse_indexes(self.v1_text), _parse_indexes(self.sqlite_text))
        v1_view = self.v1_text[self.v1_text.index("CREATE VIEW model_score_rankings") :]
        sqlite_view = self.sqlite_text[self.sqlite_text.index("CREATE VIEW IF NOT EXISTS model_score_rankings") :]
        self.assertEqual(_canon_view(v1_view), _canon_view(sqlite_view))
        rankable = tuple(t for t in domain.TRUST_TIERS if domain.TRUST_TIER_RULES[t]["rankable"])
        self.assertEqual(_enum_check(v1_view), rankable)

    def test_flyway_v1_checks_foreign_keys_and_ranking_view_execute(self) -> None:
        connection = sqlite3.connect(":memory:")
        self.addCleanup(connection.close)
        connection.execute("PRAGMA foreign_keys = ON")
        # SQLite type-affinity shim for execution only: SQLite rejects multi-word
        # TIMESTAMP(6) WITH TIME ZONE syntax. Exact PostgreSQL/H2 type mapping is
        # checked statically above and by Hibernate ddl-auto=validate in mvn verify.
        sqlite_compatible_v1 = re.sub(r"TIMESTAMP\(6\)\s+WITH\s+TIME\s+ZONE", "TEXT", self.v1_text, flags=re.IGNORECASE)
        connection.executescript(sqlite_compatible_v1)

        now = "2026-01-01T00:00:00Z"
        connection.execute(
            "INSERT INTO server_instances (id, server_key, kind, display_name, base_url, status,"
            " created_at, updated_at, last_seen_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (ZERO_UUID, "sidecar", "spring_score_service", "Sidecar", "http://127.0.0.1:8081", "online", now, now, now),
        )
        with self.assertRaises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO server_instances (id, server_key, kind, display_name, base_url, status,"
                " created_at, updated_at, last_seen_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (str(uuid.uuid4()), "bad", "quantum_cloud", "Bad", "http://127.0.0.1:1", "online", now, now, now),
            )

        def insert_run(run_id: str, key: str) -> None:
            connection.execute(
                "INSERT INTO service_runs (id, idempotency_key, server_id, run_kind, task_name, status,"
                " duration_ms, work_verified, record_digest, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (run_id, key, ZERO_UUID, "solve", "interval_scheduling_qaoa", "ok", 12, True, SHA_A, now),
            )

        run_id = str(uuid.uuid4())
        insert_run(run_id, "parity:run:0001")
        with self.assertRaises(sqlite3.IntegrityError):
            insert_run(str(uuid.uuid4()), "parity:run:0001")

        def insert_score(
            score_id: str,
            key: str,
            tier: str,
            value: float,
            *,
            direction: str = "maximize",
            metric: str = "objective",
            scorer: str | None = None,
            executed: bool = False,
        ) -> None:
            connection.execute(
                "INSERT INTO model_scores (id, idempotency_key, run_id, subject_kind, subject_id, task_name,"
                " metric_name, metric_value, direction, trust_tier, backend, config_sha256, scorer_sha256,"
                " candidate_code_executed, evidence, record_digest, created_at)"
                " VALUES (?, ?, ?, 'solver', ?, 'interval_scheduling_qaoa', ?, ?, ?, ?, 'local-cpu', ?, ?, ?, 'fixture', ?, ?)",
                (score_id, key, run_id, key[:20], metric, value, direction, tier, SHA_A, scorer, executed, SHA_B, now),
            )

        with self.assertRaises(sqlite3.IntegrityError):
            insert_score(str(uuid.uuid4()), "parity:bad:rescore", "trusted_rescore", 23.0, scorer=None)
        with self.assertRaises(sqlite3.IntegrityError):
            insert_score(str(uuid.uuid4()), "parity:bad:exec", "local_simulator", 23.0, executed=True)
        with self.assertRaises(sqlite3.IntegrityError):
            insert_score(str(uuid.uuid4()), "parity:bad:value", "local_simulator", 2.0e150)

        insert_score(str(uuid.uuid4()), "parity:sim:low", "local_simulator", 21.0)
        insert_score(str(uuid.uuid4()), "parity:sim:high", "local_simulator", 23.0)
        insert_score(str(uuid.uuid4()), "parity:exact", "exact_classical", 23.0)
        insert_score(str(uuid.uuid4()), "parity:claim", "untrusted_candidate_claim", 999.0)
        insert_score(str(uuid.uuid4()), "parity:council", "advisory_council", 1000.0)
        insert_score(
            str(uuid.uuid4()), "parity:min:slow", "classical_heuristic", 9.0, direction="minimize", metric="wall_ms"
        )
        insert_score(
            str(uuid.uuid4()), "parity:min:fast", "classical_heuristic", 4.0, direction="minimize", metric="wall_ms"
        )

        sim_rows = connection.execute(
            "SELECT subject_id, rank_position FROM model_score_rankings"
            " WHERE trust_tier = 'local_simulator' AND metric_name = 'objective' ORDER BY rank_position"
        ).fetchall()
        self.assertEqual(sim_rows, [("parity:sim:high", 1), ("parity:sim:low", 2)])
        min_rows = connection.execute(
            "SELECT subject_id, rank_position FROM model_score_rankings"
            " WHERE metric_name = 'wall_ms' ORDER BY rank_position"
        ).fetchall()
        self.assertEqual(min_rows, [("parity:min:fast", 1), ("parity:min:slow", 2)])
        tiers_in_view = {row[0] for row in connection.execute("SELECT DISTINCT trust_tier FROM model_score_rankings")}
        self.assertEqual(tiers_in_view, {"local_simulator", "exact_classical", "classical_heuristic"})

        connection.execute("DELETE FROM server_instances WHERE id = ?", (ZERO_UUID,))
        remaining_fk = connection.execute("SELECT server_id FROM service_runs WHERE id = ?", (run_id,)).fetchone()
        self.assertEqual(remaining_fk, (None,))

    def test_jpa_entities_match_flyway_columns_and_varchar_lengths(self) -> None:
        v1_tables = _parse_tables(self.v1_text)
        v1_indexes = _parse_indexes(self.v1_text)
        entities = {
            "ServerInstanceEntity": "server_instances",
            "ServiceRunEntity": "service_runs",
            "ModelScoreEntity": "model_scores",
            "CouncilSessionEntity": "council_sessions",
        }
        type_families = {
            "long": "BIGINT",
            "Long": "BIGINT",
            "int": "INTEGER",
            "Integer": "INTEGER",
            "double": "DOUBLE PRECISION",
            "Double": "DOUBLE PRECISION",
            "boolean": "BOOLEAN",
            "Boolean": "BOOLEAN",
            "OffsetDateTime": "TIMESTAMP(6) WITH TIME ZONE",
        }
        enum_names = {
            "ServerKind",
            "ServerStatus",
            "RunKind",
            "RunStatus",
            "SubjectKind",
            "MetricDirection",
            "TrustTier",
            "CouncilMode",
            "CouncilVerdict",
        }
        for class_name, table_name in entities.items():
            with self.subTest(entity=class_name):
                raw = _strip_java_comments((JAVA_ROOT / "entity" / f"{class_name}.java").read_text(encoding="utf-8"))
                self.assertIn(f'@Table(name = "{table_name}"', raw)
                mapped: set[str] = set()
                # Match each field declaration together with its preceding annotations.
                field_pattern = re.compile(
                    r"((?:@\w+(?:\([^;{}]*?\))?\s*)*)private\s+(\w+)\s+(\w+)\s*;",
                    re.DOTALL,
                )
                for match in field_pattern.finditer(raw):
                    annotations, java_type, field_name = match.groups()
                    if "@ManyToOne" in annotations:
                        join = re.search(r'@JoinColumn\(name\s*=\s*"(\w+)"', annotations)
                        self.assertIsNotNone(join, field_name)
                        col = join.group(1)
                    else:
                        col_match = re.search(r"@Column\(([^)]*)\)", annotations)
                        name_match = re.search(r'name\s*=\s*"(\w+)"', col_match.group(1)) if col_match else None
                        col = name_match.group(1) if name_match else _snake(field_name)
                        self.assertIn(col, v1_tables[table_name]["columns"], f"{class_name}.{field_name}")
                        ddl = v1_tables[table_name]["columns"][col]
                        is_pk = "@Id" in annotations
                        nullable_false = bool(col_match and "nullable = false" in col_match.group(1))
                        ddl_upper = ddl.upper()
                        self.assertEqual(
                            is_pk or nullable_false,
                            "NOT NULL" in ddl_upper or "PRIMARY KEY" in ddl_upper,
                            f"{table_name}.{col}",
                        )
                        if java_type == "String":
                            length_match = (
                                re.search(r"length\s*=\s*([\d_]+)", col_match.group(1)) if col_match else None
                            )
                            self.assertIsNotNone(
                                length_match, f"String {class_name}.{field_name} needs explicit length"
                            )
                            length = int(length_match.group(1).replace("_", ""))
                            self.assertRegex(ddl, rf"^{col} VARCHAR\({length}\)(?=\s|$)", f"{table_name}.{col}")
                        elif java_type in type_families:
                            self.assertIn(type_families[java_type], ddl.upper(), f"{table_name}.{col}")
                        elif java_type in enum_names:
                            self.assertIn("@Enumerated(EnumType.STRING)", annotations, field_name)
                            self.assertRegex(ddl, rf"^{col} VARCHAR\(\d+\)(?=\s|$)", f"{table_name}.{col}")
                        else:
                            self.fail(f"Unexpected field type {java_type} on {class_name}.{field_name}")
                    mapped.add(col)
                self.assertEqual(mapped, set(v1_tables[table_name]["columns"]), f"{table_name} unmapped columns")
                declared_indexes = set(re.findall(r'@Index\(name\s*=\s*"(\w+)"', raw))
                ddl_indexes = {name for name, target in v1_indexes.items() if target.startswith(f"{table_name}(")}
                self.assertEqual(declared_indexes, ddl_indexes)

    def test_dtos_match_canonical_input_fields_and_size_limits(self) -> None:
        guard = (DOMAIN_DIR / "PayloadGuard.java").read_text(encoding="utf-8")
        guard_patterns = set(re.findall(r"public static final String (\w+_REGEX)", guard))
        v1_tables = _parse_tables(self.v1_text)
        cases = [
            ("ServerUpsertRequest", domain.SERVER_INPUT_FIELDS, "server_instances"),
            ("RunRecordRequest", domain.RUN_INPUT_FIELDS, "service_runs"),
            ("ScoreRecordRequest", domain.SCORE_INPUT_FIELDS, "model_scores"),
            ("CouncilSessionRequest", domain.COUNCIL_INPUT_FIELDS, "council_sessions"),
        ]
        for dto_name, fields, table in cases:
            with self.subTest(dto=dto_name):
                raw = _strip_java_comments((JAVA_ROOT / "dto" / f"{dto_name}.java").read_text(encoding="utf-8"))
                header = re.search(rf"public record {dto_name}\((.*?)\)\s*\{{", raw, re.DOTALL)
                self.assertIsNotNone(header, dto_name)
                components = _split_top_level(header.group(1), generics=True)
                names: list[str] = []
                for component in components:
                    comp_match = re.search(r"([A-Za-z0-9_<>?,. ]+)\s+(\w+)$", re.sub(r"\s+", " ", component).strip())
                    self.assertIsNotNone(comp_match, component)
                    field_name = comp_match.group(2)
                    names.append(field_name)
                    for pattern_ref in re.findall(r"PayloadGuard\.(\w+)", component):
                        self.assertIn(pattern_ref, guard_patterns)
                    size = re.search(r"@Size\(max\s*=\s*([\d_]+)\)", component)
                    if size and comp_match.group(1).split()[-1] == "String":
                        col = _snake(field_name)
                        expected = int(size.group(1).replace("_", ""))
                        self.assertRegex(
                            v1_tables[table]["columns"][col],
                            rf"^{col} VARCHAR\({expected}\)(?=\s|$)",
                            f"{dto_name}.{field_name}",
                        )
                self.assertEqual(names, list(fields))

    def test_credential_body_guard_is_wired_as_body_advice(self) -> None:
        source = (JAVA_ROOT / "web/CredentialBodyGuardAdvice.java").read_text(encoding="utf-8")
        # RequestBodyAdviceAdapter applies without the AOP starter; assert that wiring, plus
        # that the guard actually runs on the deserialized tree rather than on raw text.
        self.assertIn("@RestControllerAdvice", source)
        self.assertIn("extends RequestBodyAdviceAdapter", source)
        self.assertIn("public boolean supports(", source)
        self.assertIn("public Object afterBodyRead(", source)
        self.assertIn("guard.guardTree(mapper.valueToTree(body)", source)
        pom = (SERVICE / "pom.xml").read_text(encoding="utf-8")
        self.assertNotIn("spring-boot-starter-aop", pom)

    def test_configuration_is_fail_closed_and_contains_no_secrets(self) -> None:
        app = yaml.safe_load((SERVICE / "src/main/resources/application.yml").read_text(encoding="utf-8"))
        self.assertEqual(app["server"]["address"], "${SCORE_SERVICE_HOST:127.0.0.1}")
        self.assertEqual(app["server"]["error"]["include-stacktrace"], "never")
        self.assertEqual(app["server"]["error"]["include-message"], "never")
        self.assertIs(app["spring"]["jpa"]["open-in-view"], False)
        self.assertEqual(app["spring"]["jpa"]["hibernate"]["ddl-auto"], "validate")
        self.assertIs(app["spring"]["jpa"]["properties"]["hibernate"]["jdbc"]["batch_size"] > 0, True)
        self.assertIs(app["spring"]["jackson"]["deserialization"]["fail-on-unknown-properties"], True)
        self.assertIs(app["spring"]["jackson"]["deserialization"]["fail-on-trailing-tokens"], True)
        self.assertEqual(app["spring"]["datasource"]["password"], "${SCORE_DB_PASSWORD:}")
        self.assertEqual(app["studio"]["scores"]["boundary"], "${SCORE_BOUNDARY:local}")
        self.assertEqual(app["studio"]["scores"]["trusted-scorer-ready"], "${SCORE_TRUSTED_SCORER_READY:false}")
        self.assertEqual(
            app["studio"]["scores"]["isolation-integration-passed"],
            "${SCORE_ISOLATION_INTEGRATION_PASSED:false}",
        )
        for profile in ("h2mem", "postgres"):
            doc = yaml.safe_load(
                (SERVICE / f"src/main/resources/application-{profile}.yml").read_text(encoding="utf-8")
            )
            self.assertEqual(doc["spring"]["jpa"]["hibernate"]["ddl-auto"], "validate")
        postgres_text = (SERVICE / "src/main/resources/application-postgres.yml").read_text(encoding="utf-8")
        self.assertIn("${SPRING_DATASOURCE_PASSWORD}", postgres_text)
        self.assertIn("SCORE_FLYWAY_URL", postgres_text)

        for path in sorted((SERVICE / "src/main/resources").glob("application*.yml")) + [SERVICE / ".env.example"]:
            text = path.read_text(encoding="utf-8")
            self.assertIsNone(domain._CREDENTIAL_TEXT_RE.search(text), f"Credential-like text in {path.name}")
        env_example = (SERVICE / ".env.example").read_text(encoding="utf-8")
        self.assertNotIn("supabase.co", env_example)

        pom = (SERVICE / "pom.xml").read_text(encoding="utf-8")
        self.assertIn("<java.version>17</java.version>", pom)
        self.assertIn("<failIfNoTests>true</failIfNoTests>", pom)
        self.assertIn("<failIfNoSpecifiedTests>true</failIfNoSpecifiedTests>", pom)
        self.assertIn("<artifactId>flyway-core</artifactId>", pom)
        self.assertIn("<artifactId>flyway-database-postgresql</artifactId>", pom)

    def test_all_java_sources_parse_cleanly_with_javac_parser(self) -> None:
        javac, java, extra_cp = _find_jdk()
        if javac is None or java is None:
            self.skipTest("No JDK available for JavacTask.parse() syntax check")
        sources = sorted(str(path) for path in (SERVICE / "src").rglob("*.java"))
        self.assertGreaterEqual(len(sources), 40)
        checker = """
import com.sun.source.util.JavacTask;
import java.io.File;
import java.util.Arrays;
import java.util.List;
import javax.tools.Diagnostic;
import javax.tools.DiagnosticCollector;
import javax.tools.JavaCompiler;
import javax.tools.JavaFileObject;
import javax.tools.StandardJavaFileManager;
import javax.tools.ToolProvider;

public final class JavaSyntaxCheck {
  public static void main(String[] args) throws Exception {
    JavaCompiler compiler = ToolProvider.getSystemJavaCompiler();
    if (compiler == null) {
      compiler = (JavaCompiler) Class.forName("com.sun.tools.javac.api.JavacTool")
          .getDeclaredConstructor().newInstance();
    }
    DiagnosticCollector<JavaFileObject> diagnostics = new DiagnosticCollector<>();
    try (StandardJavaFileManager files = compiler.getStandardFileManager(diagnostics, null, null)) {
      List<File> inputs = Arrays.stream(args).map(File::new).toList();
      JavacTask task = (JavacTask) compiler.getTask(
          null, files, diagnostics, List.of("--source", "17", "-proc:none", "-nowarn"), null,
          files.getJavaFileObjectsFromFiles(inputs));
      task.parse();
    }
    for (Diagnostic<? extends JavaFileObject> item : diagnostics.getDiagnostics()) {
      if (item.getKind() == Diagnostic.Kind.ERROR) {
        System.err.println(item);
      }
    }
    long errors = diagnostics.getDiagnostics().stream()
        .filter(item -> item.getKind() == Diagnostic.Kind.ERROR).count();
    if (errors > 0) System.exit(1);
    System.out.println("Parsed " + args.length + " Java sources with 0 syntax errors.");
  }
}
"""
        with tempfile.TemporaryDirectory(prefix="score-parse-") as tmp:
            tmp_path = Path(tmp)
            source_file = tmp_path / "JavaSyntaxCheck.java"
            source_file.write_text(checker, encoding="utf-8")
            built = subprocess.run(
                [javac, "-nowarn", "-d", tmp, str(source_file)],
                text=True,
                capture_output=True,
                timeout=30,
                check=False,
            )
            self.assertEqual(built.returncode, 0, built.stderr)
            classpath = os.pathsep.join(part for part in [tmp, extra_cp] if part)
            parsed = subprocess.run(
                [java, "-cp", classpath, "JavaSyntaxCheck", *sources],
                text=True,
                capture_output=True,
                timeout=30,
                check=False,
            )
            self.assertEqual(parsed.returncode, 0, parsed.stderr)
            self.assertIn(f"Parsed {len(sources)} Java sources with 0 syntax errors.", parsed.stdout)

            # Self-test: the parser check must fail on a genuinely broken Java source.
            broken = tmp_path / "Broken.java"
            broken.write_text("public class Broken {", encoding="utf-8")
            rejected = subprocess.run(
                [java, "-cp", classpath, "JavaSyntaxCheck", str(broken)],
                text=True,
                capture_output=True,
                timeout=30,
                check=False,
            )
            self.assertNotEqual(rejected.returncode, 0)


def _find_jdk() -> tuple[str | None, str | None, str]:
    homes: list[Path] = []
    for env_key in ("JAVA_HOME",):
        if os.environ.get(env_key):
            homes.append(Path(os.environ[env_key]))
    for binary in (shutil.which("javac"), shutil.which("java")):
        if binary:
            homes.append(Path(binary).resolve().parent.parent)
    homes.append(Path("/tmp/jdk-full"))
    seen: set[Path] = set()
    for home in homes:
        if home in seen:
            continue
        seen.add(home)
        javac = home / "bin/javac"
        java = home / "bin/java"
        if javac.is_file() and java.is_file():
            # Needed only for classpath-based JDKs without a jdk.compiler module image;
            # full JDKs resolve ToolProvider.getSystemJavaCompiler() directly.
            jars = [
                str(jar) for jar in (home / "lib/jdk.compiler.jar", home / "lib/jdk.internal.opt.jar") if jar.is_file()
            ]
            return str(javac), str(java), os.pathsep.join(jars)
    return None, None, ""


if __name__ == "__main__":
    unittest.main()
