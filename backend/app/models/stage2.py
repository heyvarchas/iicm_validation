from datetime import datetime, timezone
from enum import StrEnum
from typing import Any
import uuid

from sqlalchemy import (
    BigInteger,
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


class Stage2Status(StrEnum):
    """Lifecycle states for Stage 2 processing."""

    PENDING = "pending"
    QUEUED = "queued"
    RENAMING = "renaming"
    EXTRACTING_IMAGES = "extracting_images"
    SEARCHING_SOURCES = "searching_sources"
    PACKAGING = "packaging"
    COMPLETED = "completed"
    COMPLETED_WITH_WARNINGS = "completed_with_warnings"
    FAILED = "failed"


class RenameStatus(StrEnum):
    """Outcome of naming convention validation and renaming for a single file."""

    ALREADY_COMPLIANT = "already_compliant"
    RENAMED = "renamed"
    RENAMED_WITH_COLLISION_SUFFIX = "renamed_with_collision_suffix"
    SKIPPED_EXCLUDED = "skipped_excluded"
    FAILED = "failed"


class ImageSearchStatus(StrEnum):
    """Outcome of reverse-image source discovery for an extracted image."""

    PENDING = "pending"
    QUEUED = "queued"
    MATCHES_FOUND = "matches_found"
    NO_RELIABLE_MATCH = "no_reliable_match"
    NOT_ASSESSABLE = "not_assessable"
    FILTERED_OUT = "filtered_out"
    REUSED_FROM_DUPLICATE = "reused_from_duplicate"
    PROVIDER_NOT_CONFIGURED = "provider_not_configured"
    PROVIDER_TIMEOUT = "provider_timeout"
    PROVIDER_RATE_LIMITED = "provider_rate_limited"
    PROVIDER_UNAVAILABLE = "provider_unavailable"
    PROVIDER_ERROR = "provider_error"


class ConfidenceClassification(StrEnum):
    """Transparent reliability/similarity bucket (not a calibrated probability)."""

    HIGH_CONFIDENCE = "high_confidence"
    MODERATE_SIMILARITY = "moderate_similarity"
    LOW_SIMILARITY = "low_similarity"
    PROVIDER_MATCH = "provider_match"
    NO_RELIABLE_MATCH = "no_reliable_match"
    NOT_ASSESSABLE = "not_assessable"
    FILTERED_OUT = "filtered_out"
    PROVIDER_ERROR = "provider_error"


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:16]}"


class Stage2Run(TimestampMixin, Base):
    """Tracks Stage 2 naming validation, image extraction, and reverse-image discovery state."""

    __tablename__ = "stage2_runs"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: _new_id("s2")
    )
    submission_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("submissions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    run_number: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    status: Mapped[str] = mapped_column(
        String(40), nullable=False, default=Stage2Status.QUEUED.value, index=True
    )
    current_operation: Mapped[str | None] = mapped_column(String(255), nullable=True)
    job_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)

    # Naming convention metadata
    competition_id: Mapped[str] = mapped_column(String(64), nullable=False)
    event_code: Mapped[str] = mapped_column(String(16), nullable=False)
    iit_code: Mapped[str] = mapped_column(String(32), nullable=False)
    is_temporary_iit_code: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    iit_code_source: Mapped[str] = mapped_column(
        String(64), nullable=False, default="configured_default"
    )
    iit_code_note: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Naming summary counts
    total_files_inspected: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    already_compliant_files: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    renamed_files: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    failed_renames: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    collision_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    skipped_files: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    # Image extraction & source discovery summary counts
    total_images_discovered: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    assessable_images: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    unique_images_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    duplicate_images_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    near_duplicate_images_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    filtered_out_images_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    images_not_assessable: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    images_analysed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    images_with_high_confidence_match: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0
    )
    images_no_reliable_match: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    provider_error_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    # Reverse image search provider info (never stores secrets)
    search_provider: Mapped[str] = mapped_column(String(64), nullable=False, default="none")
    provider_configured: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    provider_status_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Storage & manifest pointers
    stage2_storage_path: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    manifest_path: Mapped[str | None] = mapped_column(String(1024), nullable=True)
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

    rename_operations: Mapped[list["FileRenameOperation"]] = relationship(
        back_populates="stage2_run",
        cascade="all, delete-orphan",
        order_by="FileRenameOperation.original_path",
    )
    extracted_images: Mapped[list["ExtractedImage"]] = relationship(
        back_populates="stage2_run",
        cascade="all, delete-orphan",
        order_by="ExtractedImage.created_at",
    )
    search_jobs: Mapped[list["ImageSourceSearchJob"]] = relationship(
        back_populates="stage2_run",
        cascade="all, delete-orphan",
        order_by="ImageSourceSearchJob.created_at",
    )


class FileRenameOperation(Base):
    """Per-file naming convention validation and rename audit record."""

    __tablename__ = "file_rename_operations"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: _new_id("ren")
    )
    submission_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("submissions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    stage2_run_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("stage2_runs.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    file_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("submission_files.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    competition_id: Mapped[str] = mapped_column(String(64), nullable=False)
    event_code: Mapped[str] = mapped_column(String(16), nullable=False)
    iit_code: Mapped[str] = mapped_column(String(32), nullable=False)
    is_temporary_iit_code: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    original_path: Mapped[str] = mapped_column(String(1024), nullable=False)
    original_filename: Mapped[str] = mapped_column(String(512), nullable=False)
    stage1_path: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    stage1_filename: Mapped[str | None] = mapped_column(String(512), nullable=True)

    expected_prefix: Mapped[str] = mapped_column(String(64), nullable=False)
    final_path: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    final_filename: Mapped[str | None] = mapped_column(String(512), nullable=True)

    compliance_issue: Mapped[str] = mapped_column(
        String(64), nullable=False, default="compliant"
    )
    was_already_compliant: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    rename_occurred: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    collision_detected: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    collision_resolution: Mapped[str | None] = mapped_column(Text, nullable=True)

    status: Mapped[str] = mapped_column(
        String(48), nullable=False, default=RenameStatus.RENAMED.value
    )
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    source_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    final_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    included_in_download: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    details_json: Mapped[dict[str, Any]] = mapped_column(
        JSON, nullable=False, default=dict
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )

    stage2_run: Mapped["Stage2Run"] = relationship(back_populates="rename_operations")


class ExtractedImage(Base):
    """Metadata and traceability record for every standalone or embedded image discovered."""

    __tablename__ = "extracted_images"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: _new_id("img")
    )
    submission_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("submissions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    stage2_run_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("stage2_runs.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    parent_file_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("submission_files.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    parent_original_path: Mapped[str] = mapped_column(String(1024), nullable=False)
    parent_final_path: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    image_location: Mapped[str | None] = mapped_column(String(512), nullable=True)
    extraction_method: Mapped[str] = mapped_column(String(128), nullable=False)
    is_standalone: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    assessable: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    not_assessable_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    filtered_out: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    filter_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    width: Mapped[int | None] = mapped_column(Integer, nullable=True)
    height: Mapped[int | None] = mapped_column(Integer, nullable=True)
    image_format: Mapped[str | None] = mapped_column(String(64), nullable=True)
    mime_type: Mapped[str | None] = mapped_column(String(128), nullable=True)
    size_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)

    sha256: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    perceptual_hash: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)

    is_exact_duplicate: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    duplicate_of_image_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    near_duplicate_of_image_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    near_duplicate_hamming_distance: Mapped[int | None] = mapped_column(Integer, nullable=True)

    extracted_storage_path: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    thumbnail_storage_path: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(
        JSON, nullable=False, default=dict
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )

    stage2_run: Mapped["Stage2Run"] = relationship(back_populates="extracted_images")
    search_job: Mapped["ImageSourceSearchJob | None"] = relationship(
        back_populates="extracted_image",
        uselist=False,
        cascade="all, delete-orphan",
    )


class ImageSourceSearchJob(TimestampMixin, Base):
    """Reverse-image search execution state and summary for one extracted image."""

    __tablename__ = "image_source_search_jobs"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: _new_id("srch")
    )
    submission_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("submissions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    stage2_run_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("stage2_runs.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    extracted_image_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("extracted_images.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
        index=True,
    )
    parent_file_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("submission_files.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    search_provider: Mapped[str] = mapped_column(String(64), nullable=False, default="none")
    search_status: Mapped[str] = mapped_column(
        String(48), nullable=False, default=ImageSearchStatus.PENDING.value, index=True
    )
    confidence_threshold: Mapped[float] = mapped_column(Float, nullable=False, default=0.85)
    total_candidates_returned: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    high_confidence_match_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    top_match_classification: Mapped[str] = mapped_column(
        String(48),
        nullable=False,
        default=ConfidenceClassification.NO_RELIABLE_MATCH.value,
    )
    meets_threshold: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    summary_message: Mapped[str] = mapped_column(
        Text, nullable=False, default="No reliable online match found."
    )
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_details: Mapped[str | None] = mapped_column(Text, nullable=True)
    reused_from_job_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    raw_evidence_json: Mapped[dict[str, Any]] = mapped_column(
        JSON, nullable=False, default=dict
    )
    searched_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    stage2_run: Mapped["Stage2Run"] = relationship(back_populates="search_jobs")
    extracted_image: Mapped["ExtractedImage"] = relationship(back_populates="search_job")
    candidates: Mapped[list["ImageSourceCandidate"]] = relationship(
        back_populates="search_job",
        cascade="all, delete-orphan",
        order_by="ImageSourceCandidate.rank",
    )


class ImageSourceCandidate(Base):
    """Individual candidate source URL returned by a reverse-image search provider."""

    __tablename__ = "image_source_candidates"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: _new_id("cand")
    )
    search_job_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("image_source_search_jobs.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    extracted_image_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("extracted_images.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    rank: Mapped[int] = mapped_column(Integer, nullable=False)
    is_primary_result: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    source_page_url: Mapped[str] = mapped_column(Text, nullable=False)
    matched_image_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    page_title: Mapped[str | None] = mapped_column(String(512), nullable=True)
    domain: Mapped[str | None] = mapped_column(String(255), nullable=True)
    match_type: Mapped[str] = mapped_column(String(64), nullable=False, default="unknown")

    raw_provider_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    similarity_score: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    score_explanation: Mapped[str] = mapped_column(Text, nullable=False, default="")
    confidence_classification: Mapped[str] = mapped_column(
        String(48),
        nullable=False,
        default=ConfidenceClassification.LOW_SIMILARITY.value,
    )
    meets_threshold: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    url_validated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    url_validation_note: Mapped[str | None] = mapped_column(String(255), nullable=True)
    evidence_json: Mapped[dict[str, Any]] = mapped_column(
        JSON, nullable=False, default=dict
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )

    search_job: Mapped["ImageSourceSearchJob"] = relationship(back_populates="candidates")
