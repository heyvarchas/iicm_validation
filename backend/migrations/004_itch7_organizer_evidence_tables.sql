-- Migration 004: Itch 7 Organizer Evidence Management & Audit Trail Schema
-- Applied idempotently by app.database.migrations / init_db()

CREATE TABLE IF NOT EXISTS organizer_evidence (
    id VARCHAR(36) PRIMARY KEY,
    evidence_category VARCHAR(48) NOT NULL,
    competition_id VARCHAR(64) NOT NULL,
    event_name VARCHAR(160) NOT NULL DEFAULT 'Inter IIT Cultural Meet 9.0',
    submission_id VARCHAR(36) REFERENCES submissions(id) ON DELETE SET NULL,
    participant_id VARCHAR(128),
    original_filename VARCHAR(512) NOT NULL,
    storage_path VARCHAR(1024) NOT NULL,
    sha256 VARCHAR(64) NOT NULL,
    size_bytes BIGINT NOT NULL DEFAULT 0,
    mime_type VARCHAR(128) NOT NULL DEFAULT 'application/octet-stream',
    detected_format VARCHAR(64) NOT NULL DEFAULT 'unknown',
    source_type VARCHAR(64) NOT NULL DEFAULT 'manual_upload',
    source_platform VARCHAR(128),
    source_timestamp TIMESTAMPTZ,
    source_timestamp_raw VARCHAR(128),
    source_timezone VARCHAR(64),
    imported_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    verification_status VARCHAR(32) NOT NULL DEFAULT 'pending',
    is_duplicate BOOLEAN NOT NULL DEFAULT FALSE,
    duplicate_of_evidence_id VARCHAR(36),
    evaluator_notes TEXT NOT NULL DEFAULT '',
    metadata_json JSON NOT NULL DEFAULT '{}',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_organizer_evidence_category ON organizer_evidence (evidence_category);
CREATE INDEX IF NOT EXISTS ix_organizer_evidence_competition_id ON organizer_evidence (competition_id);
CREATE INDEX IF NOT EXISTS ix_organizer_evidence_submission_id ON organizer_evidence (submission_id);
CREATE INDEX IF NOT EXISTS ix_organizer_evidence_participant_id ON organizer_evidence (participant_id);
CREATE INDEX IF NOT EXISTS ix_organizer_evidence_sha256 ON organizer_evidence (sha256);
CREATE INDEX IF NOT EXISTS ix_organizer_evidence_status ON organizer_evidence (verification_status);

CREATE TABLE IF NOT EXISTS organizer_timestamp_records (
    id VARCHAR(36) PRIMARY KEY,
    evidence_id VARCHAR(36) NOT NULL REFERENCES organizer_evidence(id) ON DELETE CASCADE,
    record_type VARCHAR(32) NOT NULL,
    competition_id VARCHAR(64) NOT NULL,
    submission_id VARCHAR(36) REFERENCES submissions(id) ON DELETE SET NULL,
    matched_file_id VARCHAR(36) REFERENCES submission_files(id) ON DELETE SET NULL,
    participant_id VARCHAR(128),
    screenshot_identifier VARCHAR(512),
    official_timestamp TIMESTAMPTZ,
    official_timestamp_raw VARCHAR(128) NOT NULL,
    original_timezone VARCHAR(64),
    source_platform VARCHAR(128),
    source_filename VARCHAR(512),
    row_number INTEGER,
    imported_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    organizer_notes TEXT NOT NULL DEFAULT '',
    match_status VARCHAR(32) NOT NULL DEFAULT 'unmatched',
    match_confidence VARCHAR(32) NOT NULL DEFAULT 'none',
    verification_status VARCHAR(32) NOT NULL DEFAULT 'unmatched',
    metadata_json JSON NOT NULL DEFAULT '{}',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_org_ts_evidence_id ON organizer_timestamp_records (evidence_id);
CREATE INDEX IF NOT EXISTS ix_org_ts_record_type ON organizer_timestamp_records (record_type);
CREATE INDEX IF NOT EXISTS ix_org_ts_competition_id ON organizer_timestamp_records (competition_id);
CREATE INDEX IF NOT EXISTS ix_org_ts_submission_id ON organizer_timestamp_records (submission_id);
CREATE INDEX IF NOT EXISTS ix_org_ts_matched_file_id ON organizer_timestamp_records (matched_file_id);
CREATE INDEX IF NOT EXISTS ix_org_ts_participant_id ON organizer_timestamp_records (participant_id);
CREATE INDEX IF NOT EXISTS ix_org_ts_match_status ON organizer_timestamp_records (match_status);
CREATE INDEX IF NOT EXISTS ix_org_ts_verification_status ON organizer_timestamp_records (verification_status);

CREATE TABLE IF NOT EXISTS organizer_asset_files (
    id VARCHAR(36) PRIMARY KEY,
    evidence_id VARCHAR(36) NOT NULL REFERENCES organizer_evidence(id) ON DELETE CASCADE,
    competition_id VARCHAR(64) NOT NULL,
    relative_path VARCHAR(1024) NOT NULL,
    filename VARCHAR(512) NOT NULL,
    storage_path VARCHAR(1024) NOT NULL,
    sha256 VARCHAR(64) NOT NULL,
    perceptual_hash VARCHAR(32),
    mime_type VARCHAR(128) NOT NULL DEFAULT 'application/octet-stream',
    detected_format VARCHAR(64) NOT NULL DEFAULT 'unknown',
    size_bytes BIGINT NOT NULL DEFAULT 0,
    width INTEGER,
    height INTEGER,
    metadata_json JSON NOT NULL DEFAULT '{}',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_org_assets_evidence_id ON organizer_asset_files (evidence_id);
CREATE INDEX IF NOT EXISTS ix_org_assets_competition_id ON organizer_asset_files (competition_id);
CREATE INDEX IF NOT EXISTS ix_org_assets_sha256 ON organizer_asset_files (sha256);
CREATE INDEX IF NOT EXISTS ix_org_assets_phash ON organizer_asset_files (perceptual_hash);

CREATE TABLE IF NOT EXISTS evidence_audit_logs (
    id VARCHAR(36) PRIMARY KEY,
    evidence_id VARCHAR(36) NOT NULL REFERENCES organizer_evidence(id) ON DELETE CASCADE,
    submission_id VARCHAR(36),
    action VARCHAR(64) NOT NULL,
    previous_status VARCHAR(32),
    new_status VARCHAR(32),
    note TEXT NOT NULL DEFAULT '',
    details_json JSON NOT NULL DEFAULT '{}',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_evidence_audit_evidence_id ON evidence_audit_logs (evidence_id);
CREATE INDEX IF NOT EXISTS ix_evidence_audit_submission_id ON evidence_audit_logs (submission_id);
CREATE INDEX IF NOT EXISTS ix_evidence_audit_action ON evidence_audit_logs (action);
