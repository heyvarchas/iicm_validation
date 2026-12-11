from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.models.compliance import HumanReviewDecision
from app.schemas.submission import ProcessingEventSchema


class ComplianceCountsSchema(BaseModel):
    total_rules_in_competition: int
    total_applicable_rules: int
    compliant_rules: int
    confirmed_violations: int
    potential_violations: int
    manual_review_findings: int
    not_verifiable_rules: int
    not_applicable_rules: int
    rules_requiring_human_review: int
    deterministic_verified_denominator: int = 0
    deterministic_compliance_ratio: float | None = None
    verification_coverage_ratio: float | None = None
    methodology_note: str = ""


class ComplianceRunSchema(BaseModel):
    """Public summary of a compliance evaluation run (never exposes internal disk paths)."""

    id: str
    submission_id: str
    competition_id: str
    stage2_run_id: str | None = None
    stage5_run_id: str | None = None
    run_number: int
    evaluation_status: str
    current_operation: str | None = None
    job_id: str | None = None
    overall_status: str
    overall_status_reason: str
    stage1_available: bool
    stage2_available: bool
    stage5_available: bool
    partial_evidence_warning: str | None = None
    json_report_available: bool
    pdf_report_available: bool
    iit_code: str | None = None
    iit_code_status: str | None = None
    event_code: str | None = None
    organizer_evidence_summary: dict[str, Any] = Field(default_factory=dict)
    error_message: str | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class ComplianceEvidenceSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    rule_evaluation_id: str
    source_stage: str
    source_file_id: str | None = None
    source_filename: str | None = None
    evidence_type: str
    evidence_description: str
    technical_details: dict[str, Any] = Field(default_factory=dict)
    document_page: int | None = None
    video_timestamp_seconds: float | None = None
    rulebook_page: int | None = None
    created_at: datetime


class HumanReviewSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    rule_evaluation_id: str
    evaluation_run_id: str
    submission_id: str
    rule_id: str
    reviewer_decision: str
    previous_decision: str | None = None
    reviewer_note: str
    related_evidence_ids: list[str] = Field(default_factory=list)
    automated_status_snapshot: str
    reviewed_at: datetime
    created_at: datetime


class PenaltySummarySchema(BaseModel):
    penalty_id: str
    penalty_name: str
    penalty_wording: str
    penalty_page: int | None = None
    penalty_condition: str | None = None
    details: dict[str, Any] = Field(default_factory=dict)


class RuleEvaluationSummarySchema(BaseModel):
    id: str
    evaluation_run_id: str
    submission_id: str
    competition_id: str
    rule_id: str
    rule_title: str
    rule_category: str
    rule_policy_status: str
    rulebook_page: int
    rule_number: str | None = None
    original_wording: str
    interpretation: str
    applicability: str
    applicability_reason: str
    compliance_status: str
    severity: str
    explanation: str
    requires_human_review: bool
    manual_review_action: str | None = None
    is_ambiguous: bool
    ambiguity_notes: str | None = None
    conflicting_rule_ids: list[str] = Field(default_factory=list)
    related_file_ids: list[str] = Field(default_factory=list)
    related_stages: list[str] = Field(default_factory=list)
    used_organizer_evidence: bool = False
    penalty: PenaltySummarySchema | None = None
    latest_review_decision: str
    evidence_count: int = 0
    review_count: int = 0
    evaluated_at: datetime


class RuleEvaluationDetailResponse(BaseModel):
    submission_id: str
    rule_evaluation: RuleEvaluationSummarySchema
    evidence: list[ComplianceEvidenceSchema]
    reviews: list[HumanReviewSchema]


class ComplianceRulesListResponse(BaseModel):
    submission_id: str
    evaluation_run_id: str
    competition_id: str
    total: int
    page: int
    page_size: int
    items: list[RuleEvaluationSummarySchema]


class ComplianceSummaryResponse(BaseModel):
    submission_id: str
    competition_id: str
    competition_name: str
    compliance_status: str
    overall_status: str
    overall_status_reason: str
    run: ComplianceRunSchema | None = None
    counts: ComplianceCountsSchema
    json_report_ready: bool
    pdf_report_ready: bool
    pdf_report_download_url: str | None = None
    json_report_download_url: str | None = None
    mandatory_disclaimer: str
    events: list[ProcessingEventSchema] = Field(default_factory=list)


class ComplianceProgressResponse(BaseModel):
    submission_id: str
    evaluation_run_id: str | None = None
    status: str
    overall_status: str
    current_operation: str | None = None
    percentage_completion: float
    steps: dict[str, str]
    total_applicable_rules: int = 0
    compliant_rules: int = 0
    confirmed_violations: int = 0
    potential_violations: int = 0
    manual_review_findings: int = 0
    not_verifiable_rules: int = 0
    error_message: str | None = None
    updated_at: datetime


class ComplianceTriggerResponse(BaseModel):
    submission_id: str
    job_id: str
    status: str
    message: str
    compliance_run_id: str | None = None
    run_number: int | None = None
    organizer_evidence_audited_count: int = 0


class HumanReviewCreateRequest(BaseModel):
    rule_id: str = Field(..., min_length=3, max_length=128)
    reviewer_decision: HumanReviewDecision
    reviewer_note: str = Field(default="", max_length=4000)
    related_evidence_ids: list[str] = Field(default_factory=list)


class HumanReviewCreateResponse(BaseModel):
    submission_id: str
    review: HumanReviewSchema
    rule_evaluation: RuleEvaluationSummarySchema
    message: str


class HumanReviewsListResponse(BaseModel):
    submission_id: str
    total: int
    page: int
    page_size: int
    items: list[HumanReviewSchema]


class ComplianceHealthResponse(BaseModel):
    status: str
    compliance_evaluation_enabled: bool
    auto_chain_after_stage5: bool
    ai_red_flag_threshold: float
    rules_registry_healthy: bool
    loaded_competitions: int
    total_rules: int
    pdf_generator_available: bool
    pdf_generator_engine: str
    mandatory_disclaimer: str
