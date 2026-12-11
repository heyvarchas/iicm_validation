-- Migration 003: Itch 6 Rule-Based Compliance Evaluation & Human Review Audit Schema
-- Applied idempotently by app.database.migrations / init_db()

CREATE TABLE IF NOT EXISTS compliance_evaluation_runs (
    id VARCHAR(36) PRIMARY KEY,
    submission_id VARCHAR(36) NOT NULL REFERENCES submissions(id) ON DELETE CASCADE,
    competition_id VARCHAR(64) NOT NULL,
    stage2_run_id VARCHAR(36) REFERENCES stage2_runs(id) ON DELETE SET NULL,
    stage5_run_id VARCHAR(36) REFERENCES stage5_runs(id) ON DELETE SET NULL,
    run_number INTEGER NOT NULL DEFAULT 1,
    evaluation_status VARCHAR(40) NOT NULL DEFAULT 'queued',
    current_operation VARCHAR(255),
    job_id VARCHAR(128),
    overall_status VARCHAR(48) NOT NULL DEFAULT 'evaluation_incomplete',
    overall_status_reason TEXT NOT NULL DEFAULT '',
    total_rules_in_competition INTEGER NOT NULL DEFAULT 0,
    total_applicable_rules INTEGER NOT NULL DEFAULT 0,
    compliant_rules INTEGER NOT NULL DEFAULT 0,
    confirmed_violations INTEGER NOT NULL DEFAULT 0,
    potential_violations INTEGER NOT NULL DEFAULT 0,
    manual_review_findings INTEGER NOT NULL DEFAULT 0,
    not_verifiable_rules INTEGER NOT NULL DEFAULT 0,
    not_applicable_rules INTEGER NOT NULL DEFAULT 0,
    rules_requiring_human_review INTEGER NOT NULL DEFAULT 0,
    stage1_available BOOLEAN NOT NULL DEFAULT FALSE,
    stage2_available BOOLEAN NOT NULL DEFAULT FALSE,
    stage5_available BOOLEAN NOT NULL DEFAULT FALSE,
    partial_evidence_warning TEXT,
    json_report_path VARCHAR(1024),
    pdf_report_path VARCHAR(1024),
    error_message TEXT,
    metadata_json JSON NOT NULL DEFAULT '{}',
    started_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_compliance_runs_submission_id ON compliance_evaluation_runs (submission_id);
CREATE INDEX IF NOT EXISTS ix_compliance_runs_competition_id ON compliance_evaluation_runs (competition_id);
CREATE INDEX IF NOT EXISTS ix_compliance_runs_status ON compliance_evaluation_runs (evaluation_status);
CREATE INDEX IF NOT EXISTS ix_compliance_runs_overall_status ON compliance_evaluation_runs (overall_status);
CREATE INDEX IF NOT EXISTS ix_compliance_runs_job_id ON compliance_evaluation_runs (job_id);

CREATE TABLE IF NOT EXISTS rule_evaluations (
    id VARCHAR(36) PRIMARY KEY,
    evaluation_run_id VARCHAR(36) NOT NULL REFERENCES compliance_evaluation_runs(id) ON DELETE CASCADE,
    submission_id VARCHAR(36) NOT NULL REFERENCES submissions(id) ON DELETE CASCADE,
    competition_id VARCHAR(64) NOT NULL,
    rule_id VARCHAR(128) NOT NULL,
    rule_title VARCHAR(255) NOT NULL,
    rule_category VARCHAR(64) NOT NULL,
    rule_policy_status VARCHAR(48) NOT NULL,
    rulebook_page INTEGER NOT NULL,
    rule_number VARCHAR(64),
    original_wording TEXT NOT NULL,
    interpretation TEXT NOT NULL,
    applicability VARCHAR(48) NOT NULL DEFAULT 'applicable',
    applicability_reason TEXT NOT NULL DEFAULT '',
    compliance_status VARCHAR(48) NOT NULL DEFAULT 'not_verifiable',
    severity VARCHAR(24) NOT NULL DEFAULT 'info',
    explanation TEXT NOT NULL,
    requires_human_review BOOLEAN NOT NULL DEFAULT FALSE,
    manual_review_action TEXT,
    is_ambiguous BOOLEAN NOT NULL DEFAULT FALSE,
    ambiguity_notes TEXT,
    conflicting_rule_ids_json JSON NOT NULL DEFAULT '[]',
    related_file_ids_json JSON NOT NULL DEFAULT '[]',
    related_stages_json JSON NOT NULL DEFAULT '[]',
    penalty_id VARCHAR(128),
    penalty_name VARCHAR(255),
    penalty_wording TEXT,
    penalty_page INTEGER,
    penalty_condition TEXT,
    penalty_details_json JSON NOT NULL DEFAULT '{}',
    latest_review_decision VARCHAR(48) NOT NULL DEFAULT 'pending_review',
    evaluated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_rule_evals_run_id ON rule_evaluations (evaluation_run_id);
CREATE INDEX IF NOT EXISTS ix_rule_evals_submission_id ON rule_evaluations (submission_id);
CREATE INDEX IF NOT EXISTS ix_rule_evals_rule_id ON rule_evaluations (rule_id);
CREATE INDEX IF NOT EXISTS ix_rule_evals_category ON rule_evaluations (rule_category);
CREATE INDEX IF NOT EXISTS ix_rule_evals_status ON rule_evaluations (compliance_status);
CREATE INDEX IF NOT EXISTS ix_rule_evals_severity ON rule_evaluations (severity);
CREATE INDEX IF NOT EXISTS ix_rule_evals_review ON rule_evaluations (requires_human_review);

CREATE TABLE IF NOT EXISTS compliance_evidence (
    id VARCHAR(36) PRIMARY KEY,
    rule_evaluation_id VARCHAR(36) NOT NULL REFERENCES rule_evaluations(id) ON DELETE CASCADE,
    evaluation_run_id VARCHAR(36) NOT NULL REFERENCES compliance_evaluation_runs(id) ON DELETE CASCADE,
    submission_id VARCHAR(36) NOT NULL REFERENCES submissions(id) ON DELETE CASCADE,
    source_stage VARCHAR(32) NOT NULL,
    source_file_id VARCHAR(36) REFERENCES submission_files(id) ON DELETE SET NULL,
    source_filename VARCHAR(512),
    evidence_type VARCHAR(96) NOT NULL,
    evidence_description TEXT NOT NULL,
    technical_details_json JSON NOT NULL DEFAULT '{}',
    document_page INTEGER,
    video_timestamp_seconds DOUBLE PRECISION,
    rulebook_page INTEGER,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_compliance_evidence_rule_eval_id ON compliance_evidence (rule_evaluation_id);
CREATE INDEX IF NOT EXISTS ix_compliance_evidence_run_id ON compliance_evidence (evaluation_run_id);
CREATE INDEX IF NOT EXISTS ix_compliance_evidence_submission_id ON compliance_evidence (submission_id);
CREATE INDEX IF NOT EXISTS ix_compliance_evidence_file_id ON compliance_evidence (source_file_id);

CREATE TABLE IF NOT EXISTS human_reviews (
    id VARCHAR(36) PRIMARY KEY,
    rule_evaluation_id VARCHAR(36) NOT NULL REFERENCES rule_evaluations(id) ON DELETE CASCADE,
    evaluation_run_id VARCHAR(36) NOT NULL REFERENCES compliance_evaluation_runs(id) ON DELETE CASCADE,
    submission_id VARCHAR(36) NOT NULL REFERENCES submissions(id) ON DELETE CASCADE,
    rule_id VARCHAR(128) NOT NULL,
    reviewer_decision VARCHAR(48) NOT NULL,
    previous_decision VARCHAR(48),
    reviewer_note TEXT NOT NULL DEFAULT '',
    related_evidence_ids_json JSON NOT NULL DEFAULT '[]',
    automated_status_snapshot VARCHAR(48) NOT NULL,
    reviewed_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_human_reviews_rule_eval_id ON human_reviews (rule_evaluation_id);
CREATE INDEX IF NOT EXISTS ix_human_reviews_run_id ON human_reviews (evaluation_run_id);
CREATE INDEX IF NOT EXISTS ix_human_reviews_submission_id ON human_reviews (submission_id);
CREATE INDEX IF NOT EXISTS ix_human_reviews_rule_id ON human_reviews (rule_id);
