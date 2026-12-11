from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.submission import FileOperationSchema, ProcessingEventSchema


class AIAssessmentMetricSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    metric_name: str
    metric_category: str
    correlation_group: str
    metric_value_num: float | None = None
    metric_value_text: str | None = None
    metric_unit: str | None = None
    indicator_score: float | None = None
    weight: float
    metric_interpretation: str
    evidence_description: str
    reliability: str
    limitations: str
    detector_version: str | None = None
    contributes_to_score: bool
    details_json: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class AIAssessmentEvidenceSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    evidence_type: str
    evidence_description: str
    severity: str
    file_location: str | None = None
    video_timestamp_seconds: float | None = None
    document_page: int | None = None
    supporting_metadata_json: dict[str, Any] = Field(default_factory=dict)
    technical_details_json: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class AIAssessmentFileSummarySchema(BaseModel):
    """Per-file Stage 5 summary row (excludes internal filesystem paths)."""

    id: str
    stage5_run_id: str
    submission_id: str
    file_id: str
    filename: str
    relative_path: str
    file_type: str
    file_category: str
    assessment_status: str
    engine_used: str
    engine_version: str
    overall_score: float | None = None
    score_type: str | None = None
    is_calibrated_probability: bool
    classification: str | None = None
    red_flag: bool
    red_flag_warning: str | None = None
    evidence_sufficiency: str
    sufficiency_reason: str
    techniques_used: list[str] = Field(default_factory=list)
    detector_info: list[dict[str, Any]] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    summary_message: str
    error_message: str | None = None
    metrics_count: int = 0
    evidence_count: int = 0
    started_at: datetime | None = None
    completed_at: datetime | None = None


class Stage5FileDetailResponse(BaseModel):
    """Full detailed AI assessment for one submission file."""

    submission_id: str
    file_assessment: AIAssessmentFileSummarySchema
    metrics: list[AIAssessmentMetricSchema] = Field(default_factory=list)
    evidence: list[AIAssessmentEvidenceSchema] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)
    stage5_operations: list[FileOperationSchema] = Field(default_factory=list)


class Stage5RunSchema(BaseModel):
    """Public Stage 5 run summary (never exposes internal disk paths or credentials)."""

    id: str
    submission_id: str
    stage2_run_id: str | None = None
    run_number: int
    status: str
    current_operation: str | None = None
    job_id: str | None = None
    total_files: int
    processed_files: int
    assessed_files: int
    insufficient_evidence_files: int
    not_assessable_files: int
    failed_files: int
    red_flag_files: int
    elevated_files: int
    external_detectors_enabled: bool
    red_flag_threshold: float
    detector_summary: dict[str, Any] = Field(default_factory=dict)
    report_available: bool = False
    error_message: str | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class Stage5CountsSchema(BaseModel):
    total_files: int
    processed_files: int
    assessed_files: int
    insufficient_evidence_files: int
    not_assessable_files: int
    failed_files: int
    red_flag_files: int
    elevated_files: int


class Stage5SummaryResponse(BaseModel):
    submission_id: str
    competition_id: str
    stage5_status: str
    run: Stage5RunSchema | None = None
    counts: Stage5CountsSchema
    red_flag_threshold: float = 70.0
    red_flag_warning_text: str
    human_review_disclaimer: str
    report_ready: bool = False
    report_download_url: str | None = None
    events: list[ProcessingEventSchema] = Field(default_factory=list)


class Stage5ProgressResponse(BaseModel):
    submission_id: str
    stage5_run_id: str | None = None
    status: str
    current_operation: str | None = None
    percentage_completion: float
    steps: dict[str, str]
    total_files: int = 0
    processed_files: int = 0
    assessed_files: int = 0
    insufficient_evidence_files: int = 0
    not_assessable_files: int = 0
    failed_files: int = 0
    red_flag_files: int = 0
    error_message: str | None = None
    updated_at: datetime


class Stage5TriggerResponse(BaseModel):
    submission_id: str
    job_id: str
    status: str
    message: str


class Stage5FilesListResponse(BaseModel):
    submission_id: str
    stage5_run_id: str
    total: int
    page: int
    page_size: int
    red_flag_threshold: float = 70.0
    items: list[AIAssessmentFileSummarySchema] = Field(default_factory=list)


class Stage5EngineDescriptorSchema(BaseModel):
    engine_name: str
    display_name: str
    engine_version: str
    supported_file_types: list[str]
    availability: str
    configuration_status: str
    external_service_used: bool
    techniques: list[str]
    known_limitations: list[str]


class AIAssessmentEnginesResponse(BaseModel):
    engines: list[Stage5EngineDescriptorSchema]
    external_services_enabled: bool
    red_flag_threshold: float
    human_review_disclaimer: str


class AIAssessmentHealthResponse(BaseModel):
    status: str
    ai_assessment_enabled: bool
    auto_chain_after_stage2: bool
    red_flag_threshold: float
    external_services_enabled: bool
    external_provider: str
    max_file_size_mb: int
    per_file_timeout_seconds: int
    max_concurrency: int
    engines_available: int
    engines_total: int
    configured_detectors: list[dict[str, Any]]
    engines: list[Stage5EngineDescriptorSchema]
