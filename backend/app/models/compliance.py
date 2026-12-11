from datetime import datetime, timezone
from enum import StrEnum
from typing import Any
import uuid

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    JSON,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, TimestampMixin


class ComplianceRunStatus(StrEnum):
    """Lifecycle states for an Itch 6 rule-based compliance evaluation run."""

    PENDING = "pending"
    QUEUED = "queued"
    EVALUATING = "evaluating"
    GENERATING_REPORT = "generating_report"
    COMPLETED = "completed"
    COMPLETED_WITH_WARNINGS = "completed_with_warnings"
    FAILED = "failed"


class RuleComplianceStatus(StrEnum):
    """Canonical six-state evaluation result for a single competition rule."""

    COMPLIANT = "compliant"
    VIOLATION = "violation"
    POTENTIAL_VIOLATION = "potential_violation"
    MANUAL_REVIEW = "manual_review"
    NOT_VERIFIABLE = "not_verifiable"
    NOT_APPLICABLE = "not_applicable"


class RuleApplicability(StrEnum):
    """How an individual competition rule applies to the evaluated submission."""

    APPLICABLE = "applicable"
    CONDITIONAL_APPLIED = "conditional_applied"
    CONDITIONAL_UNESTABLISHED = "conditional_unestablished"
    NOT_APPLICABLE = "not_applicable"


class OverallComplianceStatus(StrEnum):
    """Canonical submission-level overall compliance status with explicit precedence."""

    COMPLIANT = "compliant"
    COMPLIANT_WITH_OBSERVATIONS = "compliant_with_observations"
    REQUIRES_REVIEW = "requires_review"
    POTENTIAL_VIOLATIONS = "potential_violations"
    NON_COMPLIANT = "non_compliant"
    EVALUATION_INCOMPLETE = "evaluation_incomplete"


class FindingSeverity(StrEnum):
    """Severity level of a compliance finding for evaluator triage."""

    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    INFO = "info"


class HumanReviewDecision(StrEnum):
    """Supported evaluator decisions in the minimal human-review workflow."""

    PENDING_REVIEW = "pending_review"
    CONFIRMED_BY_EVALUATOR = "confirmed_by_evaluator"
    DISMISSED_BY_EVALUATOR = "dismissed_by_evaluator"
    NEEDS_ADDITIONAL_INFORMATION = "needs_additional_information"


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:16]}"


class ComplianceEvaluationRun(TimestampMixin, Base):
    """
    Append-only submission-level compliance evaluation run record.
    Each rerun creates a new run_number without overwriting prior audit runs.
    """

    __tablename__ = "compliance_evaluation_runs"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: _new_id("cmp")
    )
    submission_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("submissions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    competition_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    stage2_run_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("stage2_runs.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    stage5_run_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("stage5_runs.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    run_number: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    evaluation_status: Mapped[str] = mapped_column(
        String(40), nullable=False, default=ComplianceRunStatus.QUEUED.value, index=True
    )
    current_operation: Mapped[str | None] = mapped_column(String(255), nullable=True)
    job_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)

    overall_status: Mapped[str] = mapped_column(
        String(48),
        nullable=False,
        default=OverallComplianceStatus.EVALUATION_INCOMPLETE.value,
        index=True,
    )
    overall_status_reason: Mapped[str] = mapped_column(Text, nullable=False, default="")

    # Transparent rule counts
    total_rules_in_competition: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_applicable_rules: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    compliant_rules: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    confirmed_violations: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    potential_violations: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    manual_review_findings: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    not_verifiable_rules: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    not_applicable_rules: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    rules_requiring_human_review: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    # Upstream stage availability flags
    stage1_available: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    stage2_available: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    stage5_available: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    partial_evidence_warning: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Relative storage paths (never exposed verbatim via public API)
    json_report_path: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    pdf_report_path: Mapped[str | None] = mapped_column(String(1024), nullable=True)

    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(
        JSON, nullable=False, default=dict
    )

    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    rule_evaluations: Mapped[list["RuleEvaluation"]] = relationship(
        back_populates="evaluation_run",
        cascade="all, delete-orphan",
        order_by="RuleEvaluation.rulebook_page, RuleEvaluation.rule_id",
    )


class RuleEvaluation(TimestampMixin, Base):
    """
    Immutable automated compliance evaluation record for one competition rule in a run.

    Human decisions NEVER overwrite `compliance_status`; they are stored separately
    in append-only `human_reviews` rows.
    """

    __tablename__ = "rule_evaluations"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: _new_id("rev")
    )
    evaluation_run_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("compliance_evaluation_runs.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    submission_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("submissions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    competition_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)

    # Rulebook provenance (sourced strictly from the centralized Itch 2 rules registry)
    rule_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    rule_title: Mapped[str] = mapped_column(String(255), nullable=False)
    rule_category: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    rule_policy_status: Mapped[str] = mapped_column(String(48), nullable=False)
    rulebook_page: Mapped[int] = mapped_column(Integer, nullable=False)
    rule_number: Mapped[str | None] = mapped_column(String(64), nullable=True)
    original_wording: Mapped[str] = mapped_column(Text, nullable=False)
    interpretation: Mapped[str] = mapped_column(Text, nullable=False)

    # Applicability & automated compliance status
    applicability: Mapped[str] = mapped_column(
        String(48), nullable=False, default=RuleApplicability.APPLICABLE.value
    )
    applicability_reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    compliance_status: Mapped[str] = mapped_column(
        String(48),
        nullable=False,
        default=RuleComplianceStatus.NOT_VERIFIABLE.value,
        index=True,
    )
    severity: Mapped[str] = mapped_column(
        String(24), nullable=False, default=FindingSeverity.INFO.value, index=True
    )
    explanation: Mapped[str] = mapped_column(Text, nullable=False)
    requires_human_review: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, index=True
    )
    manual_review_action: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Ambiguity preservation
    is_ambiguous: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    ambiguity_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    conflicting_rule_ids_json: Mapped[list[str]] = mapped_column(
        JSON, nullable=False, default=list
    )

    # Traceable links to submission files and upstream stages
    related_file_ids_json: Mapped[list[str]] = mapped_column(
        JSON, nullable=False, default=list
    )
    related_stages_json: Mapped[list[str]] = mapped_column(
        JSON, nullable=False, default=list
    )

    # Rulebook-specified penalty reference (only populated when explicitly defined in rulebook)
    penalty_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    penalty_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    penalty_wording: Mapped[str | None] = mapped_column(Text, nullable=True)
    penalty_page: Mapped[int | None] = mapped_column(Integer, nullable=True)
    penalty_condition: Mapped[str | None] = mapped_column(Text, nullable=True)
    penalty_details_json: Mapped[dict[str, Any]] = mapped_column(
        JSON, nullable=False, default=dict
    )

    # Separate human review summary (NEVER modifies automated compliance_status)
    latest_review_decision: Mapped[str] = mapped_column(
        String(48),
        nullable=False,
        default=HumanReviewDecision.PENDING_REVIEW.value,
        index=True,
    )
    evaluated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )

    evaluation_run: Mapped["ComplianceEvaluationRun"] = relationship(
        back_populates="rule_evaluations"
    )
    evidence_items: Mapped[list["ComplianceEvidence"]] = relationship(
        back_populates="rule_evaluation",
        cascade="all, delete-orphan",
        order_by="ComplianceEvidence.created_at",
    )
    reviews: Mapped[list["HumanReview"]] = relationship(
        back_populates="rule_evaluation",
        cascade="all, delete-orphan",
        order_by="HumanReview.reviewed_at",
    )


class ComplianceEvidence(Base):
    """Discrete traceable evidence record linking a rule finding to Stage 1, 2, 5, or rulebook data."""

    __tablename__ = "compliance_evidence"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: _new_id("cev")
    )
    rule_evaluation_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("rule_evaluations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    evaluation_run_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("compliance_evaluation_runs.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    submission_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("submissions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    source_stage: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    source_file_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("submission_files.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    source_filename: Mapped[str | None] = mapped_column(String(512), nullable=True)
    evidence_type: Mapped[str] = mapped_column(String(96), nullable=False)
    evidence_description: Mapped[str] = mapped_column(Text, nullable=False)
    technical_details_json: Mapped[dict[str, Any]] = mapped_column(
        JSON, nullable=False, default=dict
    )
    document_page: Mapped[int | None] = mapped_column(Integer, nullable=True)
    video_timestamp_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    rulebook_page: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )

    rule_evaluation: Mapped["RuleEvaluation"] = relationship(
        back_populates="evidence_items"
    )


class HumanReview(Base):
    """
    Strictly append-only human evaluator audit event for a rule evaluation.
    Preserves full decision history and never overwrites the automated finding.
    """

    __tablename__ = "human_reviews"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: _new_id("hrv")
    )
    rule_evaluation_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("rule_evaluations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    evaluation_run_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("compliance_evaluation_runs.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    submission_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("submissions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    rule_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)

    reviewer_decision: Mapped[str] = mapped_column(String(48), nullable=False)
    previous_decision: Mapped[str | None] = mapped_column(String(48), nullable=True)
    reviewer_note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    related_evidence_ids_json: Mapped[list[str]] = mapped_column(
        JSON, nullable=False, default=list
    )
    automated_status_snapshot: Mapped[str] = mapped_column(String(48), nullable=False)
    reviewed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )

    rule_evaluation: Mapped["RuleEvaluation"] = relationship(back_populates="reviews")
