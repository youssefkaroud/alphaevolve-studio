-- Provenance-bound Studio score, run-health, server, and advisory council ledger.
-- Portable across PostgreSQL (including Supabase) and H2 in MODE=PostgreSQL.
-- Bounded VARCHAR(n) lengths intentionally match JPA @Column(length=n) so
-- Hibernate ddl-auto=validate verifies entity <-> Flyway alignment on both engines.

CREATE TABLE server_instances (
    id VARCHAR(36) PRIMARY KEY,
    server_key VARCHAR(80) NOT NULL UNIQUE,
    kind VARCHAR(32) NOT NULL CHECK (kind IN ('local_workbench', 'spring_score_service', 'upstream_runner', 'external')),
    display_name VARCHAR(120) NOT NULL,
    base_url VARCHAR(300) NOT NULL,
    version VARCHAR(40),
    status VARCHAR(16) NOT NULL CHECK (status IN ('online', 'degraded', 'offline', 'unknown')),
    execution_allowed BOOLEAN NOT NULL DEFAULT FALSE,
    readiness_digest VARCHAR(64),
    notes VARCHAR(1000),
    created_at TIMESTAMP(6) WITH TIME ZONE NOT NULL,
    updated_at TIMESTAMP(6) WITH TIME ZONE NOT NULL,
    last_seen_at TIMESTAMP(6) WITH TIME ZONE NOT NULL
);

CREATE TABLE service_runs (
    id VARCHAR(36) PRIMARY KEY,
    idempotency_key VARCHAR(128) NOT NULL UNIQUE,
    server_id VARCHAR(36) REFERENCES server_instances(id) ON DELETE SET NULL,
    run_kind VARCHAR(32) NOT NULL CHECK (run_kind IN ('solve', 'validate', 'request_preview', 'council', 'health_check', 'gated_evaluation', 'score_record')),
    task_name VARCHAR(64),
    status VARCHAR(16) NOT NULL CHECK (status IN ('ok', 'blocked', 'error', 'partial')),
    http_status INTEGER CHECK (http_status IS NULL OR (http_status BETWEEN 100 AND 599)),
    duration_ms BIGINT NOT NULL CHECK (duration_ms BETWEEN 0 AND 86400000),
    latency_budget_ms BIGINT CHECK (latency_budget_ms IS NULL OR (latency_budget_ms BETWEEN 1 AND 86400000)),
    within_budget BOOLEAN,
    run_count INTEGER NOT NULL DEFAULT 1 CHECK (run_count BETWEEN 1 AND 100000),
    spread_ms DOUBLE PRECISION CHECK (spread_ms IS NULL OR spread_ms >= 0),
    limiter VARCHAR(500),
    work_verified BOOLEAN NOT NULL,
    execution_allowed BOOLEAN NOT NULL DEFAULT FALSE,
    candidate_code_executed BOOLEAN NOT NULL DEFAULT FALSE,
    provider_calls_made INTEGER NOT NULL DEFAULT 0 CHECK (provider_calls_made >= 0),
    quantum_hardware_used BOOLEAN NOT NULL DEFAULT FALSE CHECK (quantum_hardware_used = FALSE),
    error_count INTEGER NOT NULL DEFAULT 0 CHECK (error_count >= 0),
    error_code VARCHAR(64),
    detail VARCHAR(1000),
    record_digest VARCHAR(64) NOT NULL,
    created_at TIMESTAMP(6) WITH TIME ZONE NOT NULL
);

CREATE INDEX idx_service_runs_server_created ON service_runs(server_id, created_at DESC);
CREATE INDEX idx_service_runs_kind_created ON service_runs(run_kind, created_at DESC);
CREATE INDEX idx_service_runs_task_created ON service_runs(task_name, created_at DESC);

CREATE TABLE model_scores (
    id VARCHAR(36) PRIMARY KEY,
    idempotency_key VARCHAR(128) NOT NULL UNIQUE,
    run_id VARCHAR(36) REFERENCES service_runs(id) ON DELETE SET NULL,
    subject_kind VARCHAR(16) NOT NULL CHECK (subject_kind IN ('model', 'solver', 'candidate', 'baseline', 'council')),
    subject_id VARCHAR(80) NOT NULL,
    task_name VARCHAR(64) NOT NULL,
    problem_id VARCHAR(80),
    metric_name VARCHAR(64) NOT NULL,
    metric_value DOUBLE PRECISION NOT NULL CHECK (metric_value >= -1.0e150 AND metric_value <= 1.0e150),
    direction VARCHAR(16) NOT NULL CHECK (direction IN ('maximize', 'minimize')),
    trust_tier VARCHAR(32) NOT NULL CHECK (trust_tier IN ('exact_classical', 'trusted_rescore', 'local_simulator', 'classical_heuristic', 'advisory_council', 'untrusted_candidate_claim')),
    exact_reference DOUBLE PRECISION,
    optimality_gap DOUBLE PRECISION,
    evaluations BIGINT CHECK (evaluations IS NULL OR (evaluations >= 0 AND evaluations <= 1000000000000)),
    sample_count BIGINT NOT NULL DEFAULT 1 CHECK (sample_count BETWEEN 1 AND 1000000000000),
    spread DOUBLE PRECISION CHECK (spread IS NULL OR spread >= 0),
    limiter VARCHAR(500),
    seed BIGINT,
    backend VARCHAR(80) NOT NULL,
    candidate_sha256 VARCHAR(64),
    scorer_sha256 VARCHAR(64),
    config_sha256 VARCHAR(64) NOT NULL,
    execution_allowed BOOLEAN NOT NULL DEFAULT FALSE,
    candidate_code_executed BOOLEAN NOT NULL DEFAULT FALSE,
    provider_calls_made BOOLEAN NOT NULL DEFAULT FALSE,
    quantum_hardware_used BOOLEAN NOT NULL DEFAULT FALSE CHECK (quantum_hardware_used = FALSE),
    evidence VARCHAR(1000) NOT NULL,
    record_digest VARCHAR(64) NOT NULL,
    created_at TIMESTAMP(6) WITH TIME ZONE NOT NULL,
    CHECK (trust_tier <> 'trusted_rescore' OR scorer_sha256 IS NOT NULL),
    CHECK (candidate_code_executed = FALSE OR trust_tier IN ('trusted_rescore', 'untrusted_candidate_claim'))
);

CREATE INDEX idx_model_scores_ranking ON model_scores(task_name, metric_name, trust_tier, direction);
CREATE INDEX idx_model_scores_created ON model_scores(created_at DESC);
CREATE INDEX idx_model_scores_subject ON model_scores(subject_id, created_at DESC);

CREATE TABLE council_sessions (
    id VARCHAR(36) PRIMARY KEY,
    idempotency_key VARCHAR(128) NOT NULL UNIQUE,
    run_id VARCHAR(36) REFERENCES service_runs(id) ON DELETE SET NULL,
    task_name VARCHAR(64),
    mode VARCHAR(32) NOT NULL CHECK (mode IN ('offline_deterministic', 'single_model_transcript')),
    verdict VARCHAR(16) NOT NULL CHECK (verdict IN ('approve_local', 'revise', 'blocked', 'abstain')),
    task_sha256 VARCHAR(64) NOT NULL,
    readiness_execution_allowed BOOLEAN NOT NULL DEFAULT FALSE,
    consensus_score DOUBLE PRECISION NOT NULL CHECK (consensus_score >= 0 AND consensus_score <= 1),
    vetoed_by_json VARCHAR(500) NOT NULL,
    summary VARCHAR(2000) NOT NULL,
    transcript_json VARCHAR(240000) NOT NULL,
    record_digest VARCHAR(64) NOT NULL,
    created_at TIMESTAMP(6) WITH TIME ZONE NOT NULL
);

CREATE INDEX idx_council_sessions_task_created ON council_sessions(task_name, created_at DESC);
CREATE INDEX idx_council_sessions_created ON council_sessions(created_at DESC);

CREATE VIEW model_score_rankings AS
SELECT
    id,
    task_name,
    metric_name,
    trust_tier,
    direction,
    subject_kind,
    subject_id,
    metric_value,
    optimality_gap,
    created_at,
    ROW_NUMBER() OVER (
        PARTITION BY task_name, metric_name, trust_tier
        ORDER BY
            CASE direction WHEN 'maximize' THEN -metric_value ELSE metric_value END ASC,
            created_at ASC,
            id ASC
    ) AS rank_position
FROM model_scores
WHERE trust_tier IN ('exact_classical', 'trusted_rescore', 'local_simulator', 'classical_heuristic');
