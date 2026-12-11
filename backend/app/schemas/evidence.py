from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.models.evidence import EvidenceVerificationStatus


class EvidenceAuditLogSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    evidence_id: str
    submission_id: str | None = None
    action: str
    previous_status: str | None = None
    new_status: str | None = None
    note: str
    details: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class OrganizerTimestampRecordSchema(BaseModel):
    id: str
    evidence_id: str
    record_type: str
    competition_id: str
    submission_id: str | None = None
    matched_file_id: str | None = None
    participant_id: str | None = None
    screenshot_identifier: str | None = None
    official_timestamp: datetime | None = None
    official_timestamp_raw: str
    original_timezone: str | None = None
    source_platform: str | None = None
    source_filename: str | None = None
    row_number: int | None = None
    imported_at: datetime
    organizer_notes: str = ""
    match_status: str
    match_confidence: str
    verification_status: str
    metadata: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime
    updated_at: datetime


class OrganizerAssetFileSchema(BaseModel):
    id: str
    evidence_id: str
    competition_id: str
    relative_path: str
    filename: str
    sha256: str
    perceptual_hash: str | None = None
    mime_type: str
    detected_format: str
    size_bytes: int
    width: int | None = None
    height: int | None = None
    download_url: str
    metadata: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class OrganizerEvidenceSummarySchema(BaseModel):
    """Public organizer evidence summary (NEVER exposes internal filesystem paths)."""

    id: str
    evidence_category: str
    competition_id: str
    event_name: str
    submission_id: str | None = None
    participant_id: str | None = None
    original_filename: str
    sha256: str
    size_bytes: int
    mime_type: str
    detected_format: str
    source_type: str
    source_platform: str | None = None
    source_timestamp: datetime | None = None
    source_timestamp_raw: str | None = None
    source_timezone: str | None = None
    imported_at: datetime
    verification_status: str
    is_duplicate: bool = False
    duplicate_of_evidence_id: str | None = None
    evaluator_notes: str = ""
    metadata: dict[str, Any] = Field(default_factory=dict)
    download_url: str
    timestamp_records_count: int = 0
    asset_files_count: int = 0
    audit_log_count: int = 0
    created_at: datetime
    updated_at: datetime


class OrganizerEvidenceDetailResponse(BaseModel):
    evidence: OrganizerEvidenceSummarySchema
    integrity_verified: bool
    timestamp_records: list[OrganizerTimestampRecordSchema] = Field(default_factory=list)
    asset_files: list[OrganizerAssetFileSchema] = Field(default_factory=list)
    audit_logs: list[EvidenceAuditLogSchema] = Field(default_factory=list)
    dependent_rule_ids: list[str] = Field(default_factory=list)


class EvidenceStatusCountsSchema(BaseModel):
    total: int = 0
    pending: int = 0
    matched: int = 0
    unmatched: int = 0
    verified: int = 0
    rejected: int = 0
    requires_review: int = 0


class OrganizerEvidenceListResponse(BaseModel):
    total: int
    page: int
    page_size: int
    counts: EvidenceStatusCountsSchema
    items: list[OrganizerEvidenceSummarySchema]


class EvidenceUploadResponse(BaseModel):
    evidence: OrganizerEvidenceSummarySchema
    message: str


class TimestampImportResponse(BaseModel):
    evidence: OrganizerEvidenceSummarySchema
    summary: dict[str, int]
    records: list[OrganizerTimestampRecordSchema]
    message: str


class EvidenceAssociateRequest(BaseModel):
    submission_id: str | None = Field(default=None, max_length=64)
    participant_id: str | None = Field(default=None, max_length=128)
    timestamp_record_id: str | None = Field(default=None, max_length=64)
    matched_file_id: str | None = Field(default=None, max_length=64)
    note: str = Field(default="", max_length=2000)


class EvidenceVerifyRequest(BaseModel):
    verification_status: EvidenceVerificationStatus
    evaluator_notes: str = Field(default="", max_length=4000)
    timestamp_record_ids: list[str] = Field(default_factory=list)


class EvidenceNoteRequest(BaseModel):
    note: str = Field(..., min_length=1, max_length=4000)


class EvidenceAuditHistoryResponse(BaseModel):
    evidence_id: str
    total: int
    items: list[EvidenceAuditLogSchema]


class UnmatchedEvidenceQueueResponse(BaseModel):
    competition_id: str | None = None
    unmatched_evidence_total: int
    unmatched_timestamp_records_total: int
    unmatched_evidence: list[OrganizerEvidenceSummarySchema]
    unmatched_timestamp_records: list[OrganizerTimestampRecordSchema]


class StockMatchRecordSchema(BaseModel):
    match_type: str
    organizer_evidence_id: str
    organizer_evidence_filename: str
    organizer_verification_status: str
    asset_file_id: str
    asset_filename: str
    asset_relative_path: str
    asset_sha256: str
    submission_file_id: str | None = None
    submission_filename: str | None = None
    extracted_image_id: str | None = None
    matched_sha256: str | None = None
    hamming_distance: int | None = None
    provenance_note: str


class StockPackMatchSummarySchema(BaseModel):
    packs_available: int
    verified_packs_available: int
    total_catalogued_assets: int
    distinct_exact_sha256_count: int
    distinct_verified_exact_sha256_count: int
    distinct_visual_similarity_count: int
    exact_sha256_matches: list[StockMatchRecordSchema] = Field(default_factory=list)
    visual_similarity_matches: list[StockMatchRecordSchema] = Field(default_factory=list)


class OrganizerAssetInventoryResponse(BaseModel):
    competition_id: str | None = None
    submission_id: str | None = None
    total_packs: int
    total_assets: int
    packs: list[OrganizerEvidenceSummarySchema]
    assets: list[OrganizerAssetFileSchema]
    submission_matches: StockPackMatchSummarySchema | None = None


class BaseAnimationComparisonSchema(BaseModel):
    evidence_id: str
    filename: str
    sha256: str
    verification_status: str
    event_name: str
    evaluator_notes: str = ""
    base_download_url: str
    base_video_metadata: dict[str, Any] = Field(default_factory=dict)
    submitted_video_file_id: str | None = None
    submitted_video_filename: str | None = None
    submitted_video_sha256: str | None = None
    submitted_video_download_url: str | None = None
    submitted_video_metadata: dict[str, Any] = Field(default_factory=dict)
    factual_comparison: dict[str, Any] = Field(default_factory=dict)
    limitations_notice: str


class BaseAnimationsListResponse(BaseModel):
    competition_id: str | None = None
    submission_id: str | None = None
    total: int
    items: list[BaseAnimationComparisonSchema]


class EvidenceRequirementStatusSchema(BaseModel):
    category: str
    label: str
    scope: str
    dependent_rule_ids: list[str]
    description: str
    status: str  # verified | present_unverified | missing
    linked_evidence_count: int
    linked_record_count: int
    verified_count: int


class SubmissionEvidenceOverviewResponse(BaseModel):
    submission_id: str
    competition_id: str
    competition_name: str
    validator_uploaded_at: datetime
    evidence_items: list[OrganizerEvidenceSummarySchema]
    timestamp_records: list[OrganizerTimestampRecordSchema]
    requirements: list[EvidenceRequirementStatusSchema]
    missing_categories: list[str]
    unmatched_competition_evidence_count: int
    unmatched_competition_timestamp_records_count: int
    stock_pack_matches: StockPackMatchSummarySchema
    base_animation_comparisons: list[BaseAnimationComparisonSchema]


class EvidenceHealthResponse(BaseModel):
    status: str
    storage_evidence_area_ready: bool
    xlsx_import_supported: bool
    ffprobe_available: bool
    total_evidence_records: int
    unmatched_records: int
    supported_categories: list[str]
