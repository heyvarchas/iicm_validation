from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.submission import FileOperationSchema, ProcessingEventSchema


class Stage2NamingCounts(BaseModel):
    total_files_inspected: int
    already_compliant_files: int
    renamed_files: int
    failed_renames: int
    collision_count: int
    skipped_files: int


class Stage2ImageDiscoveryCounts(BaseModel):
    total_images_discovered: int
    assessable_images: int
    unique_images_count: int
    duplicate_images_count: int
    near_duplicate_images_count: int
    filtered_out_images_count: int
    images_not_assessable: int
    images_analysed: int
    images_with_high_confidence_match: int
    images_no_reliable_match: int
    provider_error_count: int


class Stage2RunSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    submission_id: str
    run_number: int
    status: str
    current_operation: str | None = None
    job_id: str | None = None
    competition_id: str
    event_code: str
    iit_code: str
    is_temporary_iit_code: bool
    iit_code_source: str
    iit_code_note: str | None = None
    search_provider: str
    provider_configured: bool
    provider_status_message: str | None = None
    stage2_storage_path: str | None = None
    manifest_path: str | None = None
    error_message: str | None = None
    metadata_json: dict[str, Any] = Field(default_factory=dict)
    started_at: datetime | None = None
    completed_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class FileRenameOperationSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    submission_id: str
    stage2_run_id: str
    file_id: str
    competition_id: str
    event_code: str
    iit_code: str
    is_temporary_iit_code: bool
    original_path: str
    original_filename: str
    stage1_path: str | None = None
    stage1_filename: str | None = None
    expected_prefix: str
    final_path: str | None = None
    final_filename: str | None = None
    compliance_issue: str
    was_already_compliant: bool
    rename_occurred: bool
    collision_detected: bool
    collision_resolution: str | None = None
    status: str
    reason: str
    error_message: str | None = None
    source_sha256: str | None = None
    final_sha256: str | None = None
    included_in_download: bool
    details_json: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class ImageSourceCandidateSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    search_job_id: str
    extracted_image_id: str
    rank: int
    is_primary_result: bool
    source_page_url: str
    matched_image_url: str | None = None
    page_title: str | None = None
    domain: str | None = None
    match_type: str
    raw_provider_score: float | None = None
    similarity_score: float
    score_explanation: str
    confidence_classification: str
    meets_threshold: bool
    url_validated: bool
    url_validation_note: str | None = None
    evidence_json: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class ImageSourceSearchJobSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    submission_id: str
    stage2_run_id: str
    extracted_image_id: str
    parent_file_id: str
    search_provider: str
    search_status: str
    confidence_threshold: float
    total_candidates_returned: int
    high_confidence_match_count: int
    top_match_classification: str
    meets_threshold: bool
    summary_message: str
    error_code: str | None = None
    error_details: str | None = None
    reused_from_job_id: str | None = None
    raw_evidence_json: dict[str, Any] = Field(default_factory=dict)
    searched_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class ExtractedImageWithDiscoverySchema(BaseModel):
    id: str
    submission_id: str
    stage2_run_id: str
    parent_file_id: str
    parent_original_path: str
    parent_final_path: str | None = None
    image_location: str | None = None
    extraction_method: str
    is_standalone: bool
    assessable: bool
    not_assessable_reason: str | None = None
    filtered_out: bool
    filter_reason: str | None = None
    width: int | None = None
    height: int | None = None
    image_format: str | None = None
    mime_type: str | None = None
    size_bytes: int | None = None
    sha256: str | None = None
    perceptual_hash: str | None = None
    is_exact_duplicate: bool
    duplicate_of_image_id: str | None = None
    near_duplicate_of_image_id: str | None = None
    near_duplicate_hamming_distance: int | None = None
    thumbnail_url: str | None = None
    metadata_json: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime

    # Search summary & primary top-2 reliable matches
    search_job: ImageSourceSearchJobSchema | None = None
    primary_matches: list[ImageSourceCandidateSchema] = Field(default_factory=list)


class Stage2SummaryResponse(BaseModel):
    submission_id: str
    competition_id: str
    stage2_status: str
    run: Stage2RunSchema | None = None
    naming_counts: Stage2NamingCounts
    image_counts: Stage2ImageDiscoveryCounts
    download_ready: bool
    events: list[ProcessingEventSchema] = Field(default_factory=list)


class Stage2ProgressResponse(BaseModel):
    submission_id: str
    stage2_run_id: str | None = None
    status: str
    current_operation: str | None = None
    percentage_completion: float
    steps: dict[str, str] = Field(default_factory=dict)
    is_temporary_iit_code: bool = False
    iit_code: str | None = None
    event_code: str | None = None
    renamed_files: int = 0
    total_files_inspected: int = 0
    total_images_discovered: int = 0
    images_analysed: int = 0
    error_message: str | None = None
    updated_at: datetime


class Stage2TriggerResponse(BaseModel):
    submission_id: str
    job_id: str
    status: str
    message: str


class Stage2NamingListResponse(BaseModel):
    submission_id: str
    stage2_run_id: str
    iit_code: str
    event_code: str
    is_temporary_iit_code: bool
    iit_code_note: str | None = None
    total: int
    page: int
    page_size: int
    items: list[FileRenameOperationSchema]


class Stage2NamingFileDetailResponse(BaseModel):
    submission_id: str
    rename: FileRenameOperationSchema
    stage2_operations: list[FileOperationSchema] = Field(default_factory=list)


class Stage2ImagesListResponse(BaseModel):
    submission_id: str
    stage2_run_id: str
    search_provider: str
    provider_configured: bool
    provider_status_message: str | None = None
    total: int
    page: int
    page_size: int
    items: list[ExtractedImageWithDiscoverySchema]


class Stage2ImageDetailResponse(BaseModel):
    image: ExtractedImageWithDiscoverySchema
    all_candidates_count: int
    internal_audit_candidates: list[ImageSourceCandidateSchema] = Field(default_factory=list)
