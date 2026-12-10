from datetime import datetime, timezone
from enum import StrEnum
from typing import Any
import uuid

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    JSON,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, TimestampMixin


class SubmissionStatus(StrEnum):
    """Lifecycle states for a submission across Stage 1 processing."""

    UPLOADING = "uploading"
    QUEUED = "queued"
    EXTRACTING = "extracting"
    INSPECTING = "inspecting"
    CONVERTING = "converting"
    VALIDATING = "validating"
    COMPLETED = "completed"
    COMPLETED_WITH_WARNINGS = "completed_with_warnings"
    FAILED = "failed"


class UploadMode(StrEnum):
    """How the submission was supplied during ingestion."""

    ZIP = "zip"
    FILES = "files"
    FOLDER = "folder"


class DetectionStatus(StrEnum):
    """Outcome of comparing file extension against actual magic/signature inspection."""

    EXTENSION_MATCHES = "extension_matches"
    EXTENSION_MISMATCH = "extension_mismatch"
    UNKNOWN_FORMAT = "unknown_format"
    CORRUPTED = "corrupted"
    ARCHIVE_CONTAINER = "archive_container"


class FileProcessingOutcome(StrEnum):
    """Canonical Stage 1 per-file evaluation and conversion outcomes."""

    EXPLICITLY_PERMITTED = "EXPLICITLY_PERMITTED"
    EXPLICITLY_PROHIBITED = "EXPLICITLY_PROHIBITED"
    UNSPECIFIED = "UNSPECIFIED"
    ACTUAL_FORMAT_MISMATCH = "ACTUAL_FORMAT_MISMATCH"
    CONVERSION_REQUIRED = "CONVERSION_REQUIRED"
    CONVERSION_SUCCESSFUL = "CONVERSION_SUCCESSFUL"
    CONVERSION_FAILED = "CONVERSION_FAILED"
    MANUAL_REVIEW_REQUIRED = "MANUAL_REVIEW_REQUIRED"
    UNCHANGED = "UNCHANGED"


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:16]}"


class Submission(TimestampMixin, Base):
    """Top-level submission audit record preserving original and processed storage roots."""

    __tablename__ = "submissions"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: _new_id("sub")
    )
    competition_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    competition_name: Mapped[str] = mapped_column(String(160), nullable=False)
    original_filename: Mapped[str] = mapped_column(String(512), nullable=False)
    upload_mode: Mapped[str] = mapped_column(
        String(32), nullable=False, default=UploadMode.ZIP.value
    )
    status: Mapped[str] = mapped_column(
        String(40), nullable=False, default=SubmissionStatus.QUEUED.value, index=True
    )
    current_stage: Mapped[str] = mapped_column(
        String(32), nullable=False, default="stage1"
    )
    current_operation: Mapped[str | None] = mapped_column(String(255), nullable=True)
    job_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)

    total_files: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    processed_files: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    compliant_files: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    converted_files: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    failed_conversions: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    manual_review_files: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    unspecified_files: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    ignored_os_files: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    original_storage_path: Mapped[str] = mapped_column(String(1024), nullable=False)
    processed_storage_path: Mapped[str] = mapped_column(String(1024), nullable=False)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(
        JSON, nullable=False, default=dict
    )

    uploaded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )
    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    files: Mapped[list["SubmissionFile"]] = relationship(
        back_populates="submission",
        cascade="all, delete-orphan",
        order_by="SubmissionFile.original_path",
    )
    operations: Mapped[list["FileOperation"]] = relationship(
        back_populates="submission",
        cascade="all, delete-orphan",
        order_by="FileOperation.created_at",
    )
    events: Mapped[list["ProcessingEvent"]] = relationship(
        back_populates="submission",
        cascade="all, delete-orphan",
        order_by="ProcessingEvent.created_at",
    )


class SubmissionFile(TimestampMixin, Base):
    """Inventory, inspection, classification, and Stage 1 result for a single submitted file."""

    __tablename__ = "submission_files"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: _new_id("fil")
    )
    submission_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("submissions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    original_path: Mapped[str] = mapped_column(String(1024), nullable=False)
    original_filename: Mapped[str] = mapped_column(String(512), nullable=False)
    original_extension: Mapped[str] = mapped_column(String(32), nullable=False, default="")

    detected_format: Mapped[str] = mapped_column(String(64), nullable=False, default="unknown")
    detected_extension: Mapped[str | None] = mapped_column(String(32), nullable=True)
    mime_type: Mapped[str] = mapped_column(
        String(128), nullable=False, default="application/octet-stream"
    )
    magic_description: Mapped[str | None] = mapped_column(String(512), nullable=True)
    file_category: Mapped[str] = mapped_column(String(64), nullable=False, default="unknown")
    detection_status: Mapped[str] = mapped_column(
        String(48), nullable=False, default=DetectionStatus.UNKNOWN_FORMAT.value
    )

    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)

    deliverable_category: Mapped[str] = mapped_column(
        String(128), nullable=False, default="unknown"
    )
    deliverable_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    deliverable_confidence: Mapped[str] = mapped_column(
        String(32), nullable=False, default="unknown"
    )
    required_format: Mapped[str | None] = mapped_column(String(255), nullable=True)
    rule_policy_status: Mapped[str] = mapped_column(
        String(48), nullable=False, default="unspecified"
    )

    processing_status: Mapped[str] = mapped_column(
        String(48),
        nullable=False,
        default=FileProcessingOutcome.MANUAL_REVIEW_REQUIRED.value,
    )
    outcome_tags: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    action_taken: Mapped[str] = mapped_column(String(255), nullable=False, default="Pending")
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="")

    processed_path: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    processed_filename: Mapped[str | None] = mapped_column(String(512), nullable=True)
    processed_format: Mapped[str | None] = mapped_column(String(64), nullable=True)
    processed_size_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    processed_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    included_in_download: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    metadata_json: Mapped[dict[str, Any]] = mapped_column(
        JSON, nullable=False, default=dict
    )

    submission: Mapped["Submission"] = relationship(back_populates="files")
    operations: Mapped[list["FileOperation"]] = relationship(
        back_populates="file",
        cascade="all, delete-orphan",
        order_by="FileOperation.created_at",
    )


class FileOperation(Base):
    """
    Append-only audit record for every inspection, conversion, copy, skip, or failure.
    Future stages (Stage 2, Stage 3) append new rows with their stage identifier without
    altering Stage 1 history.
    """

    __tablename__ = "file_operations"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: _new_id("op")
    )
    submission_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("submissions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    file_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("submission_files.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    stage: Mapped[str] = mapped_column(String(32), nullable=False, default="stage1", index=True)
    operation_type: Mapped[str] = mapped_column(String(64), nullable=False)
    original_filename: Mapped[str] = mapped_column(String(512), nullable=False)
    resulting_filename: Mapped[str | None] = mapped_column(String(512), nullable=True)
    source_format: Mapped[str | None] = mapped_column(String(64), nullable=True)
    target_format: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    resulting_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    success: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    explanation: Mapped[str] = mapped_column(Text, nullable=False)
    details_json: Mapped[dict[str, Any]] = mapped_column(
        JSON, nullable=False, default=dict
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )

    submission: Mapped["Submission"] = relationship(back_populates="operations")
    file: Mapped["SubmissionFile | None"] = relationship(back_populates="operations")


class ProcessingEvent(Base):
    """Append-only timeline of stage-level processing events for a submission."""

    __tablename__ = "processing_events"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: _new_id("evt")
    )
    submission_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("submissions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    stage: Mapped[str] = mapped_column(String(32), nullable=False, default="stage1")
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    level: Mapped[str] = mapped_column(String(16), nullable=False, default="info")
    message: Mapped[str] = mapped_column(Text, nullable=False)
    details_json: Mapped[dict[str, Any]] = mapped_column(
        JSON, nullable=False, default=dict
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )

    submission: Mapped["Submission"] = relationship(back_populates="events")
