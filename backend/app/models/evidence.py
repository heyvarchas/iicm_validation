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


class EvidenceCategory(StrEnum):
    """Canonical organizer-provided evidence categories supported in Itch 7."""

    SCREENSHOT_TIMESTAMPS = "screenshot_timestamps"
    PORTAL_SUBMISSION_TIMESTAMPS = "portal_submission_timestamps"
    ALPHA_MAP_PROOF = "alpha_map_proof"
    OFFICIAL_STOCK_PACK = "official_stock_pack"
    OFFICIAL_BASE_ANIMATION = "official_base_animation"
    MANUAL_EVALUATOR_EVIDENCE = "manual_evaluator_evidence"


class EvidenceVerificationStatus(StrEnum):
    """
    Canonical lifecycle states for organizer evidence.
    Ingestion NEVER sets status to `verified`; explicit evaluator verification is required.
    """

    PENDING = "pending"
    MATCHED = "matched"
    UNMATCHED = "unmatched"
    VERIFIED = "verified"
    REJECTED = "rejected"
    REQUIRES_REVIEW = "requires_review"


class TimestampRecordType(StrEnum):
    """Discriminator for structured timestamp rows imported from CSV/XLSX."""

    SCREENSHOT_TIMESTAMP = "screenshot_timestamp"
    PORTAL_SUBMISSION_TIMESTAMP = "portal_submission_timestamp"


class TimestampMatchStatus(StrEnum):
    """Reconciliation status for an imported timestamp row."""

    MATCHED = "matched"
    UNMATCHED = "unmatched"
    AMBIGUOUS = "ambiguous"


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:16]}"


class OrganizerEvidence(TimestampMixin, Base):
    """
    Immutable-file organizer evidence record traceable into Itch 6 compliance evaluations.

    Original uploaded files are stored write-once under `storage/evidence/{id}/original/`
    and are never modified or overwritten. Internal storage paths are never exposed verbatim
    through public APIs.
    """

    __tablename__ = "organizer_evidence"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: _new_id("evd")
    )
    evidence_category: Mapped[str] = mapped_column(String(48), nullable=False, index=True)
    competition_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    event_name: Mapped[str] = mapped_column(
        String(160), nullable=False, default="Inter IIT Cultural Meet 9.0"
    )
    submission_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("submissions.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    participant_id: Mapped[str | None] = mapped_column(
        String(128), nullable=True, index=True
    )

    original_filename: Mapped[str] = mapped_column(String(512), nullable=False)
    storage_path: Mapped[str] = mapped_column(String(1024), nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    mime_type: Mapped[str] = mapped_column(
        String(128), nullable=False, default="application/octet-stream"
    )
    detected_format: Mapped[str] = mapped_column(
        String(64), nullable=False, default="unknown"
    )

    source_type: Mapped[str] = mapped_column(
        String(64), nullable=False, default="manual_upload"
    )
    source_platform: Mapped[str | None] = mapped_column(String(128), nullable=True)

    # Strict timestamp separation: source/official timestamp vs import timestamp vs created_at
    source_timestamp: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    source_timestamp_raw: Mapped[str | None] = mapped_column(String(128), nullable=True)
    source_timezone: Mapped[str | None] = mapped_column(String(64), nullable=True)
    imported_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )

    verification_status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default=EvidenceVerificationStatus.PENDING.value,
        index=True,
    )
    is_duplicate: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    duplicate_of_evidence_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    evaluator_notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    metadata_json: Mapped[dict[str, Any]] = mapped_column(
        JSON, nullable=False, default=dict
    )

    timestamp_records: Mapped[list["OrganizerTimestampRecord"]] = relationship(
        back_populates="evidence",
        cascade="all, delete-orphan",
        order_by="OrganizerTimestampRecord.row_number, OrganizerTimestampRecord.created_at",
    )
    asset_files: Mapped[list["OrganizerAssetFile"]] = relationship(
        back_populates="evidence",
        cascade="all, delete-orphan",
        order_by="OrganizerAssetFile.relative_path",
    )
    audit_logs: Mapped[list["EvidenceAuditLog"]] = relationship(
        back_populates="evidence",
        cascade="all, delete-orphan",
        order_by="EvidenceAuditLog.created_at",
    )


class OrganizerTimestampRecord(TimestampMixin, Base):
    """
    Individual structured timestamp record imported from CSV/XLSX (Category A screenshot
    timestamps or Category B official portal submission timestamps).

    Preserves exact original timestamp text & timezone separately from import time and
    validator submission upload time.
    """

    __tablename__ = "organizer_timestamp_records"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: _new_id("tsr")
    )
    evidence_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("organizer_evidence.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    record_type: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    competition_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    submission_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("submissions.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    matched_file_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("submission_files.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    participant_id: Mapped[str | None] = mapped_column(
        String(128), nullable=True, index=True
    )
    screenshot_identifier: Mapped[str | None] = mapped_column(
        String(512), nullable=True
    )

    official_timestamp: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    official_timestamp_raw: Mapped[str] = mapped_column(String(128), nullable=False)
    original_timezone: Mapped[str | None] = mapped_column(String(64), nullable=True)

    source_platform: Mapped[str | None] = mapped_column(String(128), nullable=True)
    source_filename: Mapped[str | None] = mapped_column(String(512), nullable=True)
    row_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    imported_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )
    organizer_notes: Mapped[str] = mapped_column(Text, nullable=False, default="")

    match_status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default=TimestampMatchStatus.UNMATCHED.value,
        index=True,
    )
    match_confidence: Mapped[str] = mapped_column(
        String(32), nullable=False, default="none"
    )
    verification_status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default=EvidenceVerificationStatus.UNMATCHED.value,
        index=True,
    )
    metadata_json: Mapped[dict[str, Any]] = mapped_column(
        JSON, nullable=False, default=dict
    )

    evidence: Mapped["OrganizerEvidence"] = relationship(
        back_populates="timestamp_records"
    )


class OrganizerAssetFile(Base):
    """
    Catalogued individual asset inside an official stock pack or reference asset upload.
    Stores exact cryptographic SHA-256 and optional 64-bit dHash perceptual fingerprint
    so exact hash matches and visual similarity candidates are always kept strictly separate.
    """

    __tablename__ = "organizer_asset_files"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: _new_id("oas")
    )
    evidence_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("organizer_evidence.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    competition_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    relative_path: Mapped[str] = mapped_column(String(1024), nullable=False)
    filename: Mapped[str] = mapped_column(String(512), nullable=False)
    storage_path: Mapped[str] = mapped_column(String(1024), nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    perceptual_hash: Mapped[str | None] = mapped_column(
        String(32), nullable=True, index=True
    )
    mime_type: Mapped[str] = mapped_column(
        String(128), nullable=False, default="application/octet-stream"
    )
    detected_format: Mapped[str] = mapped_column(
        String(64), nullable=False, default="unknown"
    )
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    width: Mapped[int | None] = mapped_column(Integer, nullable=True)
    height: Mapped[int | None] = mapped_column(Integer, nullable=True)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(
        JSON, nullable=False, default=dict
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )

    evidence: Mapped["OrganizerEvidence"] = relationship(back_populates="asset_files")


class EvidenceAuditLog(Base):
    """
    Strictly append-only audit trail for every organizer evidence lifecycle event:
    ingestion, import, duplicate block, association, reconciliation, verification,
    rejection, note updates, integrity checks, and compliance reruns.
    """

    __tablename__ = "evidence_audit_logs"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: _new_id("eal")
    )
    evidence_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("organizer_evidence.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    submission_id: Mapped[str | None] = mapped_column(
        String(36), nullable=True, index=True
    )
    action: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    previous_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    new_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    details_json: Mapped[dict[str, Any]] = mapped_column(
        JSON, nullable=False, default=dict
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )

    evidence: Mapped["OrganizerEvidence"] = relationship(back_populates="audit_logs")
