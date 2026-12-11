-- Migration 002: Stage 5 Multimodal AI-Generation Assessment Engine Schema
-- Applied idempotently by app.database.migrations / init_db()

CREATE TABLE IF NOT EXISTS stage5_runs (
    id VARCHAR(36) PRIMARY KEY,
    submission_id VARCHAR(36) NOT NULL REFERENCES submissions(id) ON DELETE CASCADE,
    stage2_run_id VARCHAR(36) REFERENCES stage2_runs(id) ON DELETE SET NULL,
    run_number INTEGER NOT NULL DEFAULT 1,
    status VARCHAR(40) NOT NULL DEFAULT 'queued',
    current_operation VARCHAR(255),
    job_id VARCHAR(128),
    total_files INTEGER NOT NULL DEFAULT 0,
    processed_files INTEGER NOT NULL DEFAULT 0,
    assessed_files INTEGER NOT NULL DEFAULT 0,
    insufficient_evidence_files INTEGER NOT NULL DEFAULT 0,
    not_assessable_files INTEGER NOT NULL DEFAULT 0,
    failed_files INTEGER NOT NULL DEFAULT 0,
    red_flag_files INTEGER NOT NULL DEFAULT 0,
    elevated_files INTEGER NOT NULL DEFAULT 0,
    external_detectors_enabled BOOLEAN NOT NULL DEFAULT FALSE,
    red_flag_threshold DOUBLE PRECISION NOT NULL DEFAULT 70.0,
    detector_summary_json JSON NOT NULL DEFAULT '{}',
    report_path VARCHAR(1024),
    error_message TEXT,
    metadata_json JSON NOT NULL DEFAULT '{}',
    started_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_stage5_runs_submission_id ON stage5_runs (submission_id);
CREATE INDEX IF NOT EXISTS ix_stage5_runs_stage2_run_id ON stage5_runs (stage2_run_id);
CREATE INDEX IF NOT EXISTS ix_stage5_runs_status ON stage5_runs (status);
CREATE INDEX IF NOT EXISTS ix_stage5_runs_job_id ON stage5_runs (job_id);

CREATE TABLE IF NOT EXISTS ai_assessment_runs (
    id VARCHAR(36) PRIMARY KEY,
    stage5_run_id VARCHAR(36) NOT NULL REFERENCES stage5_runs(id) ON DELETE CASCADE,
    submission_id VARCHAR(36) NOT NULL REFERENCES submissions(id) ON DELETE CASCADE,
    file_id VARCHAR(36) NOT NULL REFERENCES submission_files(id) ON DELETE CASCADE,
    filename VARCHAR(512) NOT NULL,
    relative_path VARCHAR(1024) NOT NULL,
    file_type VARCHAR(64) NOT NULL,
    file_category VARCHAR(64) NOT NULL DEFAULT 'unknown',
    assessment_status VARCHAR(40) NOT NULL DEFAULT 'pending',
    engine_used VARCHAR(128) NOT NULL,
    engine_version VARCHAR(64) NOT NULL,
    started_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    overall_score DOUBLE PRECISION,
    score_type VARCHAR(64),
    is_calibrated_probability BOOLEAN NOT NULL DEFAULT FALSE,
    classification VARCHAR(48),
    red_flag BOOLEAN NOT NULL DEFAULT FALSE,
    red_flag_warning TEXT,
    evidence_sufficiency VARCHAR(40) NOT NULL DEFAULT 'pending',
    sufficiency_reason TEXT NOT NULL DEFAULT '',
    techniques_used_json JSON NOT NULL DEFAULT '[]',
    detector_info_json JSON NOT NULL DEFAULT '[]',
    limitations_json JSON NOT NULL DEFAULT '[]',
    summary_message TEXT NOT NULL DEFAULT '',
    error_message TEXT,
    metadata_json JSON NOT NULL DEFAULT '{}',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_ai_assessment_runs_stage5_run_id ON ai_assessment_runs (stage5_run_id);
CREATE INDEX IF NOT EXISTS ix_ai_assessment_runs_submission_id ON ai_assessment_runs (submission_id);
CREATE INDEX IF NOT EXISTS ix_ai_assessment_runs_file_id ON ai_assessment_runs (file_id);
CREATE INDEX IF NOT EXISTS ix_ai_assessment_runs_status ON ai_assessment_runs (assessment_status);
CREATE INDEX IF NOT EXISTS ix_ai_assessment_runs_red_flag ON ai_assessment_runs (red_flag);

CREATE TABLE IF NOT EXISTS ai_assessment_metrics (
    id VARCHAR(36) PRIMARY KEY,
    assessment_run_id VARCHAR(36) NOT NULL REFERENCES ai_assessment_runs(id) ON DELETE CASCADE,
    submission_id VARCHAR(36) NOT NULL REFERENCES submissions(id) ON DELETE CASCADE,
    file_id VARCHAR(36) NOT NULL REFERENCES submission_files(id) ON DELETE CASCADE,
    metric_name VARCHAR(128) NOT NULL,
    metric_category VARCHAR(64) NOT NULL,
    correlation_group VARCHAR(64) NOT NULL DEFAULT 'independent',
    metric_value_num DOUBLE PRECISION,
    metric_value_text TEXT,
    metric_unit VARCHAR(32),
    indicator_score DOUBLE PRECISION,
    weight DOUBLE PRECISION NOT NULL DEFAULT 1.0,
    metric_interpretation TEXT NOT NULL DEFAULT '',
    evidence_description TEXT NOT NULL DEFAULT '',
    reliability VARCHAR(32) NOT NULL DEFAULT 'observational',
    limitations TEXT NOT NULL DEFAULT '',
    detector_version VARCHAR(128),
    contributes_to_score BOOLEAN NOT NULL DEFAULT FALSE,
    details_json JSON NOT NULL DEFAULT '{}',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_ai_assessment_metrics_run_id ON ai_assessment_metrics (assessment_run_id);
CREATE INDEX IF NOT EXISTS ix_ai_assessment_metrics_submission_id ON ai_assessment_metrics (submission_id);
CREATE INDEX IF NOT EXISTS ix_ai_assessment_metrics_file_id ON ai_assessment_metrics (file_id);

CREATE TABLE IF NOT EXISTS ai_assessment_evidence (
    id VARCHAR(36) PRIMARY KEY,
    assessment_run_id VARCHAR(36) NOT NULL REFERENCES ai_assessment_runs(id) ON DELETE CASCADE,
    submission_id VARCHAR(36) NOT NULL REFERENCES submissions(id) ON DELETE CASCADE,
    file_id VARCHAR(36) NOT NULL REFERENCES submission_files(id) ON DELETE CASCADE,
    evidence_type VARCHAR(96) NOT NULL,
    evidence_description TEXT NOT NULL,
    severity VARCHAR(32) NOT NULL DEFAULT 'info',
    file_location VARCHAR(512),
    video_timestamp_seconds DOUBLE PRECISION,
    document_page INTEGER,
    supporting_metadata_json JSON NOT NULL DEFAULT '{}',
    technical_details_json JSON NOT NULL DEFAULT '{}',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_ai_assessment_evidence_run_id ON ai_assessment_evidence (assessment_run_id);
CREATE INDEX IF NOT EXISTS ix_ai_assessment_evidence_submission_id ON ai_assessment_evidence (submission_id);
CREATE INDEX IF NOT EXISTS ix_ai_assessment_evidence_file_id ON ai_assessment_evidence (file_id);

CREATE TABLE IF NOT EXISTS ai_assessment_engines (
    engine_name VARCHAR(128) PRIMARY KEY,
    display_name VARCHAR(160) NOT NULL,
    engine_version VARCHAR(64) NOT NULL,
    supported_file_types_json JSON NOT NULL DEFAULT '[]',
    availability VARCHAR(32) NOT NULL DEFAULT 'available',
    configuration_status TEXT NOT NULL DEFAULT '',
    external_service_used BOOLEAN NOT NULL DEFAULT FALSE,
    known_limitations_json JSON NOT NULL DEFAULT '[]',
    techniques_json JSON NOT NULL DEFAULT '[]',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
