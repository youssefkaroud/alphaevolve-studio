PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS server_instances (
    id TEXT PRIMARY KEY,
    server_key TEXT NOT NULL UNIQUE,
    kind TEXT NOT NULL CHECK (kind IN ('local_workbench', 'spring_score_service', 'upstream_runner', 'external')),
    display_name TEXT NOT NULL,
    base_url TEXT NOT NULL,
    version TEXT,
    status TEXT NOT NULL CHECK (status IN ('online', 'degraded', 'offline', 'unknown')),
    execution_allowed INTEGER NOT NULL DEFAULT 0 CHECK (execution_allowed IN (0, 1)),
    readiness_digest TEXT,
    notes TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS service_runs (
    id TEXT PRIMARY KEY,
    idempotency_key TEXT NOT NULL UNIQUE,
    server_id TEXT REFERENCES server_instances(id) ON DELETE SET NULL,
    run_kind TEXT NOT NULL CHECK (run_kind IN ('solve', 'validate', 'request_preview', 'council', 'health_check', 'gated_evaluation', 'score_record')),
    task_name TEXT,
    status TEXT NOT NULL CHECK (status IN ('ok', 'blocked', 'error', 'partial')),
    http_status INTEGER CHECK (http_status IS NULL OR (http_status BETWEEN 100 AND 599)),
    duration_ms INTEGER NOT NULL CHECK (duration_ms BETWEEN 0 AND 86400000),
    latency_budget_ms INTEGER CHECK (latency_budget_ms IS NULL OR (latency_budget_ms BETWEEN 1 AND 86400000)),
    within_budget INTEGER CHECK (within_budget IS NULL OR within_budget IN (0, 1)),
    run_count INTEGER NOT NULL DEFAULT 1 CHECK (run_count BETWEEN 1 AND 100000),
    spread_ms REAL CHECK (spread_ms IS NULL OR spread_ms >= 0),
    limiter TEXT,
    work_verified INTEGER NOT NULL CHECK (work_verified IN (0, 1)),
    execution_allowed INTEGER NOT NULL DEFAULT 0 CHECK (execution_allowed IN (0, 1)),
    candidate_code_executed INTEGER NOT NULL DEFAULT 0 CHECK (candidate_code_executed IN (0, 1)),
    provider_calls_made INTEGER NOT NULL DEFAULT 0 CHECK (provider_calls_made >= 0),
    quantum_hardware_used INTEGER NOT NULL DEFAULT 0 CHECK (quantum_hardware_used = 0),
    error_count INTEGER NOT NULL DEFAULT 0 CHECK (error_count >= 0),
    error_code TEXT,
    detail TEXT,
    record_digest TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_service_runs_server_created ON service_runs(server_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_service_runs_kind_created ON service_runs(run_kind, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_service_runs_task_created ON service_runs(task_name, created_at DESC);

CREATE TABLE IF NOT EXISTS model_scores (
    id TEXT PRIMARY KEY,
    idempotency_key TEXT NOT NULL UNIQUE,
    run_id TEXT REFERENCES service_runs(id) ON DELETE SET NULL,
    subject_kind TEXT NOT NULL CHECK (subject_kind IN ('model', 'solver', 'candidate', 'baseline', 'council')),
    subject_id TEXT NOT NULL,
    task_name TEXT NOT NULL,
    problem_id TEXT,
    metric_name TEXT NOT NULL,
    metric_value REAL NOT NULL CHECK (metric_value >= -1e150 AND metric_value <= 1e150),
    direction TEXT NOT NULL CHECK (direction IN ('maximize', 'minimize')),
    trust_tier TEXT NOT NULL CHECK (trust_tier IN ('exact_classical', 'trusted_rescore', 'local_simulator', 'classical_heuristic', 'advisory_council', 'untrusted_candidate_claim')),
    exact_reference REAL,
    optimality_gap REAL,
    evaluations INTEGER CHECK (evaluations IS NULL OR evaluations >= 0),
    sample_count INTEGER NOT NULL DEFAULT 1 CHECK (sample_count >= 1),
    spread REAL CHECK (spread IS NULL OR spread >= 0),
    limiter TEXT,
    seed INTEGER,
    backend TEXT NOT NULL,
    candidate_sha256 TEXT,
    scorer_sha256 TEXT,
    config_sha256 TEXT NOT NULL,
    execution_allowed INTEGER NOT NULL DEFAULT 0 CHECK (execution_allowed IN (0, 1)),
    candidate_code_executed INTEGER NOT NULL DEFAULT 0 CHECK (candidate_code_executed IN (0, 1)),
    provider_calls_made INTEGER NOT NULL DEFAULT 0 CHECK (provider_calls_made IN (0, 1)),
    quantum_hardware_used INTEGER NOT NULL DEFAULT 0 CHECK (quantum_hardware_used = 0),
    evidence TEXT NOT NULL,
    record_digest TEXT NOT NULL,
    created_at TEXT NOT NULL,
    CHECK (trust_tier <> 'trusted_rescore' OR scorer_sha256 IS NOT NULL),
    CHECK (candidate_code_executed = 0 OR trust_tier IN ('trusted_rescore', 'untrusted_candidate_claim'))
);

CREATE INDEX IF NOT EXISTS idx_model_scores_ranking ON model_scores(task_name, metric_name, trust_tier, direction);
CREATE INDEX IF NOT EXISTS idx_model_scores_created ON model_scores(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_model_scores_subject ON model_scores(subject_id, created_at DESC);

CREATE TABLE IF NOT EXISTS council_sessions (
    id TEXT PRIMARY KEY,
    idempotency_key TEXT NOT NULL UNIQUE,
    run_id TEXT REFERENCES service_runs(id) ON DELETE SET NULL,
    task_name TEXT,
    mode TEXT NOT NULL CHECK (mode IN ('offline_deterministic', 'single_model_transcript')),
    verdict TEXT NOT NULL CHECK (verdict IN ('approve_local', 'revise', 'blocked', 'abstain')),
    task_sha256 TEXT NOT NULL,
    readiness_execution_allowed INTEGER NOT NULL DEFAULT 0 CHECK (readiness_execution_allowed IN (0, 1)),
    consensus_score REAL NOT NULL CHECK (consensus_score >= 0 AND consensus_score <= 1),
    vetoed_by_json TEXT NOT NULL,
    summary TEXT NOT NULL,
    transcript_json TEXT NOT NULL,
    record_digest TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_council_sessions_task_created ON council_sessions(task_name, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_council_sessions_created ON council_sessions(created_at DESC);

CREATE VIEW IF NOT EXISTS model_score_rankings AS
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
