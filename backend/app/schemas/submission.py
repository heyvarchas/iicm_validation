from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class ProcessingEventSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    submission_id: str
    stage: str
    event_type: str
    level: str
    message: str
    details_json: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class FileOperationSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    submission_id: str
    file_id: str | None = None
    stage: str
    operation_type: str
    original_filename: str
    resulting_filename: str | None = None
    source_format: str | None = None
    target_format: str | None = None
    source_sha256: str | None = None
    resulting_sha256: str | None = None
    success: bool
    explanation: str
    details_json: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class SubmissionFileSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    submission_id: str
    original_path: str
    original_filename: str
    original_extension: str
    detected_format: str
    detected_extension: str | None = None
    mime_type: str
    magic_description: str | None = None
    file_category: str
    detection_status: str
    size_bytes: int
    sha256: str
    deliverable_category: str
    deliverable_name: str | None = None
    deliverable_confidence: str
    required_format: str | None = None
    rule_policy_status: str
    processing_status: str
    outcome_tags: list[str] = Field(default_factory=list)
    action_taken: str
    reason: str
    processed_path: str | None = None
    processed_filename: str | None = None
    processed_format: str | None = None
    processed_size_bytes: int | None = None
    processed_sha256: str | None = None
    included_in_download: bool
    metadata_json: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime
    updated_at: datetime


class SubmissionFileDetailResponse(BaseModel):
    file: SubmissionFileSchema
    operations: list[FileOperationSchema] = Field(default_factory=list)


class SubmissionSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    competition_id: str
    competition_name: str
    original_filename: str
    upload_mode: str
    status: str
    current_stage: str
    current_operation: str | None = None
    job_id: str | None = None
    total_files: int
    processed_files: int
    compliant_files: int
    converted_files: int
    failed_conversions: int
    manual_review_files: int
    unspecified_files: int
    ignored_os_files: int
    total_size_bytes: int
    original_storage_path: str
    processed_storage_path: str
    error_message: str | None = None
    metadata_json: dict[str, Any] = Field(default_factory=dict)
    uploaded_at: datetime
    started_at: datetime | None = None
    completed_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class SubmissionCreateResponse(BaseModel):
    submission: SubmissionSchema
    job_id: str | None = None
    message: str


class SubmissionListResponse(BaseModel):
    total: int
    submissions: list[SubmissionSchema]


class SubmissionProgressResponse(BaseModel):
    submission_id: str
    competition_id: str
    status: str
    current_stage: str
    current_operation: str | None = None
    job_id: str | None = None
    total_files: int
    processed_files: int
    compliant_files: int
    successful_conversions: int
    failed_conversions: int
    manual_review_files: int
    unspecified_files: int
    ignored_os_files: int
    percentage_completion: float
    error_message: str | None = None
    stages: dict[str, str] = Field(default_factory=dict)
    updated_at: datetime


class SubmissionFilesResponse(BaseModel):
    submission_id: str
    total: int
    files: list[SubmissionFileSchema]


class SubmissionOperationsResponse(BaseModel):
    submission_id: str
    total: int
    operations: list[FileOperationSchema]


class Stage1Counts(BaseModel):
    total_files_inspected: int
    compliant_files: int
    converted_files: int
    failed_conversions: int
    unspecified_files: int
    manual_review_files: int
    mismatch_files: int
    prohibited_files: int
    corrupted_files: int
    ignored_os_files: int
    included_in_download: int


class Stage1SummaryResponse(BaseModel):
    submission: SubmissionSchema
    counts: Stage1Counts
    outcome_breakdown: dict[str, int]
    download_ready: bool
    stage2_status: str = "forthcoming"
    stage3_status: str = "forthcoming"
    files: list[SubmissionFileSchema]
    events: list[ProcessingEventSchema]
