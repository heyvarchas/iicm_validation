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


class Stage5RunStatus(StrEnum):
    """Lifecycle states for a submission-level Stage 5 AI assessment run."""

    PENDING = "pending"
    QUEUED = "queued"
    ASSESSING = "assessing"
    GENERATING_REPORT = "generating_report"
    COMPLETED = "completed"
    COMPLETED_WITH_WARNINGS = "completed_with_warnings"
    FAILED = "failed"


class AssessmentStatus(StrEnum):
    """Canonical per-file AI assessment status and evidence sufficiency state."""

    PENDING = "pending"
    ASSESSED = "assessed"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"
    NOT_ASSESSABLE = "not_assessable"
    ASSESSMENT_FAILED = "assessment_failed"


class ScoreClassification(StrEnum):
    """Reporting bands per agreed specification (strictly >70% triggers red flag)."""

    LOW_INDICATION = "low_indication"          # 0 - 30%
    LIMITED_INDICATION = "limited_indication"  # >30 - 50%
    ELEVATED_INDICATION = "elevated_indication"  # >50 - 70% (70.0% is NOT a red flag)
    HIGH_INDICATION = "high_indication"        # >70 - 100% (RED FLAG)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:16]}"


class Stage5Run(TimestampMixin, Base):
    """Tracks submission-level Stage 5 multimodal AI-generation assessment execution."""

    __tablename__ = "stage5_runs"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: _new_id("s5")
    )
    submission_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("submissions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    stage2_run_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("stage2_runs.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    run_number: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    status: Mapped[str] = mapped_column(
        String(40), nullable=False, default=Stage5RunStatus.QUEUED.value, index=True
    )
    current_operation: Mapped[str | None] = mapped_column(String(255), nullable=True)
    job_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)

    # Aggregate counts
    total_files: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    processed_files: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    assessed_files: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    insufficient_evidence_files: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0
    )
    not_assessable_files: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    failed_files: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    red_flag_files: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    elevated_files: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    # Detector transparency (never stores credentials or API keys)
    external_detectors_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )
    red_flag_threshold: Mapped[float] = mapped_column(Float, nullable=False, default=70.0)
    detector_summary_json: Mapped[dict[str, Any]] = mapped_column(
        JSON, nullable=False, default=dict
    )

    # Report artefacts (stored separately from Stage 1 / Stage 2 manifests)
    report_path: Mapped[str | None] = mapped_column(String(1024), nullable=True)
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

    file_assessments: Mapped[list["AIAssessmentRun"]] = relationship(
        back_populates="stage5_run",
        cascade="all, delete-orphan",
        order_by="AIAssessmentRun.filename",
    )


class AIAssessmentRun(TimestampMixin, Base):
    """Per-file AI-generation assessment run record."""

    __tablename__ = "ai_assessment_runs"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: _new_id("air")
    )
    stage5_run_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("stage5_runs.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    submission_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("submissions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    file_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("submission_files.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    filename: Mapped[str] = mapped_column(String(512), nullable=False)
    relative_path: Mapped[str] = mapped_column(String(1024), nullable=False)
    file_type: Mapped[str] = mapped_column(String(64), nullable=False)
    file_category: Mapped[str] = mapped_column(String(64), nullable=False, default="unknown")

    assessment_status: Mapped[str] = mapped_column(
        String(40), nullable=False, default=AssessmentStatus.PENDING.value, index=True
    )
    engine_used: Mapped[str] = mapped_column(String(128), nullable=False)
    engine_version: Mapped[str] = mapped_column(String(64), nullable=False)

    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    overall_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    score_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    is_calibrated_probability: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )
    classification: Mapped[str | None] = mapped_column(String(48), nullable=True)
    red_flag: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, index=True)
    red_flag_warning: Mapped[str | None] = mapped_column(Text, nullable=True)

    evidence_sufficiency: Mapped[str] = mapped_column(
        String(40), nullable=False, default=AssessmentStatus.PENDING.value
    )
    sufficiency_reason: Mapped[str] = mapped_column(Text, nullable=False, default="")

    techniques_used_json: Mapped[list[str]] = mapped_column(
        JSON, nullable=False, default=list
    )
    detector_info_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, nullable=False, default=list
    )
    limitations_json: Mapped[list[str]] = mapped_column(
        JSON, nullable=False, default=list
    )
    summary_message: Mapped[str] = mapped_column(Text, nullable=False, default="")
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(
        JSON, nullable=False, default=dict
    )

    stage5_run: Mapped["Stage5Run"] = relationship(back_populates="file_assessments")
    metrics: Mapped[list["AIAssessmentMetric"]] = relationship(
        back_populates="assessment_run",
        cascade="all, delete-orphan",
        order_by="AIAssessmentMetric.created_at",
    )
    evidence_items: Mapped[list["AIAssessmentEvidence"]] = relationship(
        back_populates="assessment_run",
        cascade="all, delete-orphan",
        order_by="AIAssessmentEvidence.created_at",
    )


class AIAssessmentMetric(Base):
    """Individual technical metric measured during a file's AI assessment."""

    __tablename__ = "ai_assessment_metrics"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: _new_id("aim")
    )
    assessment_run_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("ai_assessment_runs.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    submission_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("submissions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    file_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("submission_files.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    metric_name: Mapped[str] = mapped_column(String(128), nullable=False)
    metric_category: Mapped[str] = mapped_column(String(64), nullable=False)
    correlation_group: Mapped[str] = mapped_column(
        String(64), nullable=False, default="independent"
    )
    metric_value_num: Mapped[float | None] = mapped_column(Float, nullable=True)
    metric_value_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    metric_unit: Mapped[str | None] = mapped_column(String(32), nullable=True)
    indicator_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    weight: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)

    metric_interpretation: Mapped[str] = mapped_column(Text, nullable=False, default="")
    evidence_description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    reliability: Mapped[str] = mapped_column(
        String(32), nullable=False, default="observational"
    )
    limitations: Mapped[str] = mapped_column(Text, nullable=False, default="")
    detector_version: Mapped[str | None] = mapped_column(String(128), nullable=True)
    contributes_to_score: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )
    details_json: Mapped[dict[str, Any]] = mapped_column(
        JSON, nullable=False, default=dict
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )

    assessment_run: Mapped["AIAssessmentRun"] = relationship(back_populates="metrics")


class AIAssessmentEvidence(Base):
    """Discrete supporting evidence item tied to a file location, timestamp, or document page."""

    __tablename__ = "ai_assessment_evidence"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: _new_id("aie")
    )
    assessment_run_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("ai_assessment_runs.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    submission_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("submissions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    file_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("submission_files.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    evidence_type: Mapped[str] = mapped_column(String(96), nullable=False)
    evidence_description: Mapped[str] = mapped_column(Text, nullable=False)
    severity: Mapped[str] = mapped_column(String(32), nullable=False, default="info")
    file_location: Mapped[str | None] = mapped_column(String(512), nullable=True)
    video_timestamp_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    document_page: Mapped[int | None] = mapped_column(Integer, nullable=True)
    supporting_metadata_json: Mapped[dict[str, Any]] = mapped_column(
        JSON, nullable=False, default=dict
    )
    technical_details_json: Mapped[dict[str, Any]] = mapped_column(
        JSON, nullable=False, default=dict
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )

    assessment_run: Mapped["AIAssessmentRun"] = relationship(
        back_populates="evidence_items"
    )


class AIAssessmentEngineRecord(TimestampMixin, Base):
    """Persisted registry tracking available assessment engines, formats, and limitations."""

    __tablename__ = "ai_assessment_engines"

    engine_name: Mapped[str] = mapped_column(String(128), primary_key=True)
    display_name: Mapped[str] = mapped_column(String(160), nullable=False)
    engine_version: Mapped[str] = mapped_column(String(64), nullable=False)
    supported_file_types_json: Mapped[list[str]] = mapped_column(
        JSON, nullable=False, default=list
    )
    availability: Mapped[str] = mapped_column(
        String(32), nullable=False, default="available"
    )
    configuration_status: Mapped[str] = mapped_column(Text, nullable=False, default="")
    external_service_used: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )
    known_limitations_json: Mapped[list[str]] = mapped_column(
        JSON, nullable=False, default=list
    )
    techniques_json: Mapped[list[str]] = mapped_column(
        JSON, nullable=False, default=list
    )
