-- Migration 001: Stage 2 Naming Convention & Image Source Discovery Schema
-- Applied idempotently by app.database.migrations / init_db()

CREATE TABLE IF NOT EXISTS stage2_runs (
    id VARCHAR(36) PRIMARY KEY,
    submission_id VARCHAR(36) NOT NULL REFERENCES submissions(id) ON DELETE CASCADE,
    run_number INTEGER NOT NULL DEFAULT 1,
    status VARCHAR(40) NOT NULL DEFAULT 'queued',
    current_operation VARCHAR(255),
    job_id VARCHAR(128),
    competition_id VARCHAR(64) NOT NULL,
    event_code VARCHAR(16) NOT NULL,
    iit_code VARCHAR(32) NOT NULL,
    is_temporary_iit_code BOOLEAN NOT NULL DEFAULT FALSE,
    iit_code_source VARCHAR(64) NOT NULL DEFAULT 'configured_default',
    iit_code_note TEXT,
    total_files_inspected INTEGER NOT NULL DEFAULT 0,
    already_compliant_files INTEGER NOT NULL DEFAULT 0,
    renamed_files INTEGER NOT NULL DEFAULT 0,
    failed_renames INTEGER NOT NULL DEFAULT 0,
    collision_count INTEGER NOT NULL DEFAULT 0,
    skipped_files INTEGER NOT NULL DEFAULT 0,
    total_images_discovered INTEGER NOT NULL DEFAULT 0,
    assessable_images INTEGER NOT NULL DEFAULT 0,
    unique_images_count INTEGER NOT NULL DEFAULT 0,
    duplicate_images_count INTEGER NOT NULL DEFAULT 0,
    near_duplicate_images_count INTEGER NOT NULL DEFAULT 0,
    filtered_out_images_count INTEGER NOT NULL DEFAULT 0,
    images_not_assessable INTEGER NOT NULL DEFAULT 0,
    images_analysed INTEGER NOT NULL DEFAULT 0,
    images_with_high_confidence_match INTEGER NOT NULL DEFAULT 0,
    images_no_reliable_match INTEGER NOT NULL DEFAULT 0,
    provider_error_count INTEGER NOT NULL DEFAULT 0,
    search_provider VARCHAR(64) NOT NULL DEFAULT 'none',
    provider_configured BOOLEAN NOT NULL DEFAULT FALSE,
    provider_status_message TEXT,
    stage2_storage_path VARCHAR(1024),
    manifest_path VARCHAR(1024),
    error_message TEXT,
    metadata_json JSON NOT NULL DEFAULT '{}',
    started_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_stage2_runs_submission_id ON stage2_runs (submission_id);
CREATE INDEX IF NOT EXISTS ix_stage2_runs_status ON stage2_runs (status);
CREATE INDEX IF NOT EXISTS ix_stage2_runs_job_id ON stage2_runs (job_id);

CREATE TABLE IF NOT EXISTS file_rename_operations (
    id VARCHAR(36) PRIMARY KEY,
    submission_id VARCHAR(36) NOT NULL REFERENCES submissions(id) ON DELETE CASCADE,
    stage2_run_id VARCHAR(36) NOT NULL REFERENCES stage2_runs(id) ON DELETE CASCADE,
    file_id VARCHAR(36) NOT NULL REFERENCES submission_files(id) ON DELETE CASCADE,
    competition_id VARCHAR(64) NOT NULL,
    event_code VARCHAR(16) NOT NULL,
    iit_code VARCHAR(32) NOT NULL,
    is_temporary_iit_code BOOLEAN NOT NULL DEFAULT FALSE,
    original_path VARCHAR(1024) NOT NULL,
    original_filename VARCHAR(512) NOT NULL,
    stage1_path VARCHAR(1024),
    stage1_filename VARCHAR(512),
    expected_prefix VARCHAR(64) NOT NULL,
    final_path VARCHAR(1024),
    final_filename VARCHAR(512),
    compliance_issue VARCHAR(64) NOT NULL DEFAULT 'compliant',
    was_already_compliant BOOLEAN NOT NULL DEFAULT FALSE,
    rename_occurred BOOLEAN NOT NULL DEFAULT FALSE,
    collision_detected BOOLEAN NOT NULL DEFAULT FALSE,
    collision_resolution TEXT,
    status VARCHAR(48) NOT NULL DEFAULT 'renamed',
    reason TEXT NOT NULL DEFAULT '',
    error_message TEXT,
    source_sha256 VARCHAR(64),
    final_sha256 VARCHAR(64),
    included_in_download BOOLEAN NOT NULL DEFAULT FALSE,
    details_json JSON NOT NULL DEFAULT '{}',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_file_rename_operations_submission_id ON file_rename_operations (submission_id);
CREATE INDEX IF NOT EXISTS ix_file_rename_operations_stage2_run_id ON file_rename_operations (stage2_run_id);
CREATE INDEX IF NOT EXISTS ix_file_rename_operations_file_id ON file_rename_operations (file_id);

CREATE TABLE IF NOT EXISTS extracted_images (
    id VARCHAR(36) PRIMARY KEY,
    submission_id VARCHAR(36) NOT NULL REFERENCES submissions(id) ON DELETE CASCADE,
    stage2_run_id VARCHAR(36) NOT NULL REFERENCES stage2_runs(id) ON DELETE CASCADE,
    parent_file_id VARCHAR(36) NOT NULL REFERENCES submission_files(id) ON DELETE CASCADE,
    parent_original_path VARCHAR(1024) NOT NULL,
    parent_final_path VARCHAR(1024),
    image_location VARCHAR(512),
    extraction_method VARCHAR(128) NOT NULL,
    is_standalone BOOLEAN NOT NULL DEFAULT FALSE,
    assessable BOOLEAN NOT NULL DEFAULT TRUE,
    not_assessable_reason TEXT,
    filtered_out BOOLEAN NOT NULL DEFAULT FALSE,
    filter_reason TEXT,
    width INTEGER,
    height INTEGER,
    image_format VARCHAR(64),
    mime_type VARCHAR(128),
    size_bytes BIGINT,
    sha256 VARCHAR(64),
    perceptual_hash VARCHAR(32),
    is_exact_duplicate BOOLEAN NOT NULL DEFAULT FALSE,
    duplicate_of_image_id VARCHAR(36),
    near_duplicate_of_image_id VARCHAR(36),
    near_duplicate_hamming_distance INTEGER,
    extracted_storage_path VARCHAR(1024),
    thumbnail_storage_path VARCHAR(1024),
    metadata_json JSON NOT NULL DEFAULT '{}',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_extracted_images_submission_id ON extracted_images (submission_id);
CREATE INDEX IF NOT EXISTS ix_extracted_images_stage2_run_id ON extracted_images (stage2_run_id);
CREATE INDEX IF NOT EXISTS ix_extracted_images_parent_file_id ON extracted_images (parent_file_id);
CREATE INDEX IF NOT EXISTS ix_extracted_images_sha256 ON extracted_images (sha256);
CREATE INDEX IF NOT EXISTS ix_extracted_images_perceptual_hash ON extracted_images (perceptual_hash);

CREATE TABLE IF NOT EXISTS image_source_search_jobs (
    id VARCHAR(36) PRIMARY KEY,
    submission_id VARCHAR(36) NOT NULL REFERENCES submissions(id) ON DELETE CASCADE,
    stage2_run_id VARCHAR(36) NOT NULL REFERENCES stage2_runs(id) ON DELETE CASCADE,
    extracted_image_id VARCHAR(36) NOT NULL UNIQUE REFERENCES extracted_images(id) ON DELETE CASCADE,
    parent_file_id VARCHAR(36) NOT NULL REFERENCES submission_files(id) ON DELETE CASCADE,
    search_provider VARCHAR(64) NOT NULL DEFAULT 'none',
    search_status VARCHAR(48) NOT NULL DEFAULT 'pending',
    confidence_threshold DOUBLE PRECISION NOT NULL DEFAULT 0.85,
    total_candidates_returned INTEGER NOT NULL DEFAULT 0,
    high_confidence_match_count INTEGER NOT NULL DEFAULT 0,
    top_match_classification VARCHAR(48) NOT NULL DEFAULT 'no_reliable_match',
    meets_threshold BOOLEAN NOT NULL DEFAULT FALSE,
    summary_message TEXT NOT NULL DEFAULT 'No reliable online match found.',
    error_code VARCHAR(64),
    error_details TEXT,
    reused_from_job_id VARCHAR(36),
    raw_evidence_json JSON NOT NULL DEFAULT '{}',
    searched_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_image_source_search_jobs_submission_id ON image_source_search_jobs (submission_id);
CREATE INDEX IF NOT EXISTS ix_image_source_search_jobs_stage2_run_id ON image_source_search_jobs (stage2_run_id);
CREATE INDEX IF NOT EXISTS ix_image_source_search_jobs_extracted_image_id ON image_source_search_jobs (extracted_image_id);
CREATE INDEX IF NOT EXISTS ix_image_source_search_jobs_parent_file_id ON image_source_search_jobs (parent_file_id);
CREATE INDEX IF NOT EXISTS ix_image_source_search_jobs_search_status ON image_source_search_jobs (search_status);

CREATE TABLE IF NOT EXISTS image_source_candidates (
    id VARCHAR(36) PRIMARY KEY,
    search_job_id VARCHAR(36) NOT NULL REFERENCES image_source_search_jobs(id) ON DELETE CASCADE,
    extracted_image_id VARCHAR(36) NOT NULL REFERENCES extracted_images(id) ON DELETE CASCADE,
    rank INTEGER NOT NULL,
    is_primary_result BOOLEAN NOT NULL DEFAULT FALSE,
    source_page_url TEXT NOT NULL,
    matched_image_url TEXT,
    page_title VARCHAR(512),
    domain VARCHAR(255),
    match_type VARCHAR(64) NOT NULL DEFAULT 'unknown',
    raw_provider_score DOUBLE PRECISION,
    similarity_score DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    score_explanation TEXT NOT NULL DEFAULT '',
    confidence_classification VARCHAR(48) NOT NULL DEFAULT 'low_similarity',
    meets_threshold BOOLEAN NOT NULL DEFAULT FALSE,
    url_validated BOOLEAN NOT NULL DEFAULT FALSE,
    url_validation_note VARCHAR(255),
    evidence_json JSON NOT NULL DEFAULT '{}',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_image_source_candidates_search_job_id ON image_source_candidates (search_job_id);
CREATE INDEX IF NOT EXISTS ix_image_source_candidates_extracted_image_id ON image_source_candidates (extracted_image_id);
