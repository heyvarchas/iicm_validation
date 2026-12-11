from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.exceptions import (
    EvidenceCompetitionMismatchError,
    EvidenceDuplicateError,
    EvidenceNotFoundError,
    EvidenceValidationError,
    SubmissionFileNotFoundError,
    SubmissionNotFoundError,
)
from app.core.storage import StorageManager
from app.models.evidence import (
    EvidenceAuditLog,
    EvidenceCategory,
    EvidenceVerificationStatus,
    OrganizerAssetFile,
    OrganizerEvidence,
    OrganizerTimestampRecord,
    TimestampMatchStatus,
    _new_id,
)
from app.models.submission import ProcessingEvent, Submission, SubmissionFile
from app.processing.evidence.assets import (
    BaseAnimationComparisonItem,
    StockPackMatchSummary,
    build_base_animation_comparisons,
    extract_stock_pack_inventory,
    inspect_video_with_ffprobe,
    match_submission_against_stock_packs,
)
from app.processing.evidence.security import (
    validate_evidence_upload,
    verify_stored_file_integrity,
    write_immutable_file,
)
from app.processing.evidence.timestamps import (
    attempt_auto_match_timestamp_row,
    parse_timestamp_import_file,
    parse_timestamp_preserving_timezone,
)
from app.rules.registry import RulesRegistry, get_rules_registry

# Rulebook dependencies mapped by competition -> expected organizer evidence categories & rule IDs
COMPETITION_EVIDENCE_REQUIREMENTS: dict[str, list[dict[str, Any]]] = {
    "photoshop_battle": [
        {
            "category": EvidenceCategory.OFFICIAL_STOCK_PACK.value,
            "label": "Official Stock Image Pack (Up to 15 Images)",
            "scope": "competition",
            "dependent_rule_ids": [
                "photoshop_battle.stock_image_usage",
                "photoshop_battle.external_asset_definition",
                "photoshop_battle.stock_image_disclosure",
            ],
            "description": "Required to verify >=6 of up to 15 supplied stock images and distinguish official stock from external assets.",
        },
        {
            "category": EvidenceCategory.SCREENSHOT_TIMESTAMPS.value,
            "label": "Official 30-Minute Screenshot Timestamps (Google Form)",
            "scope": "submission",
            "dependent_rule_ids": [
                "photoshop_battle.screenshot_cadence",
                "photoshop_battle.screenshot_validity_window",
                "photoshop_battle.screenshot_delay_penalty",
                "photoshop_battle.missing_screenshot_penalties",
            ],
            "description": "Required to verify 30-minute cadence, 1-min capture/2-min submission windows, and missing-screenshot brackets.",
        },
        {
            "category": EvidenceCategory.PORTAL_SUBMISSION_TIMESTAMPS.value,
            "label": "Official Competition Portal Submission Timestamp",
            "scope": "submission",
            "dependent_rule_ids": ["photoshop_battle.late_submission_penalties"],
            "description": "Required to verify official submission time separately from validator upload time.",
        },
    ],
    "3d_sculpting_battle": [
        {
            "category": EvidenceCategory.ALPHA_MAP_PROOF.value,
            "label": "Pre-Event Alpha-Map Creation Video Proof (1 Day Prior)",
            "scope": "submission",
            "dependent_rule_ids": [
                "3d_sculpting_battle.alpha_map_video_proof",
                "3d_sculpting_battle.alpha_maps_blender",
            ],
            "description": "Required conditionally if participant used custom brush alpha maps.",
        },
        {
            "category": EvidenceCategory.SCREENSHOT_TIMESTAMPS.value,
            "label": "Official 30-Minute Screenshot Timestamps (Google Form)",
            "scope": "submission",
            "dependent_rule_ids": [
                "3d_sculpting_battle.screenshot_cadence",
                "3d_sculpting_battle.screenshot_validity_window",
                "3d_sculpting_battle.screenshot_delay_penalty",
                "3d_sculpting_battle.missing_screenshot_penalties",
            ],
            "description": "Required to verify 30-minute screenshot cadence and missing-screenshot penalties.",
        },
        {
            "category": EvidenceCategory.PORTAL_SUBMISSION_TIMESTAMPS.value,
            "label": "Official Competition Portal Submission Timestamp",
            "scope": "submission",
            "dependent_rule_ids": ["3d_sculpting_battle.late_submission_penalties"],
            "description": "Required to verify official portal submission time against event-day deadline.",
        },
    ],
    "graphic_design_competition": [
        {
            "category": EvidenceCategory.SCREENSHOT_TIMESTAMPS.value,
            "label": "Daily Screenshot Timestamps (Google Form, 45-Min Window)",
            "scope": "submission",
            "dependent_rule_ids": [
                "graphic_design_competition.daily_screenshots",
                "graphic_design_competition.missing_screenshot_penalties",
            ],
            "description": "Required to verify daily Google Form submissions (missing-screenshot boundary at 5 remains ambiguous per rulebook).",
        },
        {
            "category": EvidenceCategory.PORTAL_SUBMISSION_TIMESTAMPS.value,
            "label": "Official Competition Portal Submission Timestamp",
            "scope": "submission",
            "dependent_rule_ids": ["graphic_design_competition.late_submission_penalties"],
            "description": "Required to verify submission against Dec 24, 2026 11:59 PM IST deadline.",
        },
    ],
    "3d_animation_competition": [
        {
            "category": EvidenceCategory.OFFICIAL_BASE_ANIMATION.value,
            "label": "Official Base Animation (.mp4)",
            "scope": "competition",
            "dependent_rule_ids": [
                "3d_animation_competition.base_animation_mp4",
                "3d_animation_competition.base_animation_retention",
                "3d_animation_competition.animation_duration_10s",
            ],
            "description": "Provides side-by-side comparison workspace and factual metadata reference for human evaluators.",
        },
        {
            "category": EvidenceCategory.SCREENSHOT_TIMESTAMPS.value,
            "label": "Daily Screenshot Timestamps (Google Form, 30-Min Window)",
            "scope": "submission",
            "dependent_rule_ids": [
                "3d_animation_competition.daily_screenshots",
                "3d_animation_competition.missing_screenshot_penalties",
            ],
            "description": "Required to verify daily full-screen screenshot logs (duplicate/overlapping tiers remain ambiguous).",
        },
        {
            "category": EvidenceCategory.PORTAL_SUBMISSION_TIMESTAMPS.value,
            "label": "Official Competition Portal Submission Timestamp",
            "scope": "submission",
            "dependent_rule_ids": ["3d_animation_competition.late_submission_penalties"],
            "description": "Required to verify submission against Dec 24, 2026 11:59 PM IST deadline.",
        },
    ],
    "design_marathon": [
        {
            "category": EvidenceCategory.SCREENSHOT_TIMESTAMPS.value,
            "label": "Official Screenshot Records (>=18 per IIT, 3/Laptop, >=3/Project)",
            "scope": "submission",
            "dependent_rule_ids": [
                "design_marathon.screenshot_count",
                "design_marathon.missing_screenshot_penalties",
            ],
            "description": "Supports verifying per-laptop and per-project screenshot counts across 6 participants.",
        },
        {
            "category": EvidenceCategory.PORTAL_SUBMISSION_TIMESTAMPS.value,
            "label": "Official Competition Portal Submission Timestamp",
            "scope": "submission",
            "dependent_rule_ids": ["design_marathon.late_submission_penalties"],
            "description": "Required to verify submission against Dec 27, 2026 10:00 AM IST deadline.",
        },
        {
            "category": EvidenceCategory.OFFICIAL_STOCK_PACK.value,
            "label": "Official Problem Statements / Reference Assets (Optional)",
            "scope": "competition",
            "dependent_rule_ids": [
                "design_marathon.project_selection",
                "design_marathon.project_categories",
            ],
            "description": "Optional official reference assets or disclosed problem statements for evaluator review.",
        },
    ],
}

COMPETITION_SCOPED_CATEGORIES: frozenset[str] = frozenset(
    {
        EvidenceCategory.OFFICIAL_STOCK_PACK.value,
        EvidenceCategory.OFFICIAL_BASE_ANIMATION.value,
    }
)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _validate_competition(
    competition_id: str,
    rules_registry: RulesRegistry | None = None,
) -> str:
    reg = rules_registry or get_rules_registry()
    comp = reg.get_competition(competition_id)
    return comp.competition_id


def _validate_submission_for_competition(
    db: Session,
    submission_id: str,
    competition_id: str,
    *,
    evidence_id: str = "new_evidence",
) -> Submission:
    sub = db.get(Submission, submission_id)
    if sub is None:
        raise SubmissionNotFoundError(submission_id)
    if sub.competition_id != competition_id:
        raise EvidenceCompetitionMismatchError(
            evidence_id=evidence_id,
            evidence_competition_id=competition_id,
            submission_id=sub.id,
            submission_competition_id=sub.competition_id,
        )
    return sub


def _check_duplicate_evidence(
    db: Session,
    *,
    competition_id: str,
    category: EvidenceCategory,
    sha256: str,
    submission_id: str | None,
) -> OrganizerEvidence | None:
    stmt = select(OrganizerEvidence).where(
        OrganizerEvidence.competition_id == competition_id,
        OrganizerEvidence.evidence_category == category.value,
        OrganizerEvidence.sha256 == sha256,
    )
    if submission_id is not None:
        stmt = stmt.where(
            or_(
                OrganizerEvidence.submission_id == submission_id,
                OrganizerEvidence.submission_id.is_(None),
            )
        )
    return db.scalars(stmt.limit(1)).first()


def _append_audit_log(
    db: Session,
    *,
    evidence_id: str,
    action: str,
    submission_id: str | None = None,
    previous_status: str | None = None,
    new_status: str | None = None,
    note: str = "",
    details: dict[str, Any] | None = None,
) -> EvidenceAuditLog:
    row = EvidenceAuditLog(
        evidence_id=evidence_id,
        submission_id=submission_id,
        action=action,
        previous_status=previous_status,
        new_status=new_status,
        note=(note or "").strip(),
        details_json=details or {},
        created_at=_utc_now(),
    )
    db.add(row)
    return row


def upload_organizer_evidence(
    db: Session,
    *,
    storage: StorageManager,
    filename: str,
    data: bytes,
    category: EvidenceCategory,
    competition_id: str,
    submission_id: str | None = None,
    participant_id: str | None = None,
    event_name: str | None = None,
    source_type: str = "manual_upload",
    source_platform: str | None = None,
    source_timestamp_raw: str | None = None,
    source_timezone: str | None = None,
    evaluator_notes: str = "",
    target_rule_ids: list[str] | None = None,
    expected_sha256: str | None = None,
    settings: Settings | None = None,
    rules_registry: RulesRegistry | None = None,
) -> OrganizerEvidence:
    """
    Validate, immutably store, inspect, and register an organizer evidence file.

    Guarantees:
    - Original file is written once under `storage/evidence/{id}/original/` and never modified.
    - Ingestion NEVER sets verification_status='verified'; explicit evaluator verification is required.
    - Duplicate SHA-256 within the same competition/category is rejected cleanly with audit log.
    - Strict competition isolation is enforced whenever `submission_id` is supplied.
    """
    cfg = settings or get_settings()
    validated_comp_id = _validate_competition(competition_id, rules_registry)

    linked_sub: Submission | None = None
    if submission_id:
        linked_sub = _validate_submission_for_competition(
            db, submission_id, validated_comp_id
        )

    validated = validate_evidence_upload(
        filename=filename,
        data=data,
        category=category,
        settings=cfg,
        expected_sha256=expected_sha256,
    )

    existing_dup = _check_duplicate_evidence(
        db,
        competition_id=validated_comp_id,
        category=category,
        sha256=validated.sha256,
        submission_id=linked_sub.id if linked_sub else None,
    )
    if existing_dup is not None:
        _append_audit_log(
            db,
            evidence_id=existing_dup.id,
            submission_id=linked_sub.id if linked_sub else existing_dup.submission_id,
            action="duplicate_upload_blocked",
            previous_status=existing_dup.verification_status,
            new_status=existing_dup.verification_status,
            note=(
                f"Blocked duplicate upload '{validated.sanitized_filename}' with identical "
                f"SHA-256 ({validated.sha256[:16]}...)."
            ),
            details={
                "attempted_filename": validated.sanitized_filename,
                "sha256": validated.sha256,
            },
        )
        db.commit()
        raise EvidenceDuplicateError(
            f"Duplicate organizer evidence detected: identical SHA-256 already exists as "
            f"evidence '{existing_dup.id}' ('{existing_dup.original_filename}').",
            existing_evidence_id=existing_dup.id,
            sha256=validated.sha256,
            competition_id=validated_comp_id,
        )

    parsed_ts = None
    ts_warning: str | None = None
    if source_timestamp_raw and source_timestamp_raw.strip():
        parsed_ts = parse_timestamp_preserving_timezone(
            source_timestamp_raw, explicit_tz_column=source_timezone
        )
        ts_warning = parsed_ts.parse_warning

    evidence_id = _new_id("evd")
    dirs = storage.ensure_evidence_directories(evidence_id)
    disk_path = write_immutable_file(dirs["original"], validated.sanitized_filename, data)
    rel_storage_path = disk_path.relative_to(storage.root).as_posix()

    # Initial lifecycle status (NEVER verified on ingestion!)
    if category.value in COMPETITION_SCOPED_CATEGORIES:
        initial_status = EvidenceVerificationStatus.PENDING.value
    elif linked_sub is not None:
        initial_status = (
            EvidenceVerificationStatus.REQUIRES_REVIEW.value
            if (ts_warning or category == EvidenceCategory.ALPHA_MAP_PROOF)
            else EvidenceVerificationStatus.MATCHED.value
        )
    else:
        initial_status = EvidenceVerificationStatus.UNMATCHED.value

    metadata: dict[str, Any] = {
        "sanitized_filename": validated.sanitized_filename,
        "extension": validated.extension,
        "target_rule_ids": [r.strip() for r in (target_rule_ids or []) if r and r.strip()],
        "immutable_original": True,
    }
    if validated.metadata_mismatch_warning:
        metadata["metadata_mismatch_warning"] = validated.metadata_mismatch_warning
    if ts_warning:
        metadata["timestamp_warning"] = ts_warning

    # Video inspection for Official Base Animation & Alpha-Map Proof videos
    if validated.detected_format in ("mp4", "mov", "mkv", "webm", "avi") or validated.extension in (
        ".mp4",
        ".mov",
        ".mkv",
        ".webm",
        ".avi",
    ):
        metadata["video_inspection"] = inspect_video_with_ffprobe(disk_path)

    now = _utc_now()
    record = OrganizerEvidence(
        id=evidence_id,
        evidence_category=category.value,
        competition_id=validated_comp_id,
        event_name=(event_name or cfg.evidence_default_event_name).strip(),
        submission_id=linked_sub.id if linked_sub else None,
        participant_id=participant_id.strip() if participant_id and participant_id.strip() else None,
        original_filename=validated.sanitized_filename,
        storage_path=rel_storage_path,
        sha256=validated.sha256,
        size_bytes=validated.size_bytes,
        mime_type=validated.mime_type,
        detected_format=validated.detected_format,
        source_type=(source_type or "manual_upload").strip(),
        source_platform=source_platform.strip() if source_platform and source_platform.strip() else None,
        source_timestamp=parsed_ts.aware_utc if parsed_ts else None,
        source_timestamp_raw=parsed_ts.raw_value if parsed_ts else None,
        source_timezone=(
            parsed_ts.original_timezone
            if parsed_ts
            else (source_timezone.strip() if source_timezone and source_timezone.strip() else None)
        ),
        imported_at=now,
        verification_status=initial_status,
        evaluator_notes=(evaluator_notes or "").strip(),
        metadata_json=metadata,
    )
    db.add(record)
    db.flush()

    # Official stock pack / reference asset inventory extraction
    if category == EvidenceCategory.OFFICIAL_STOCK_PACK:
        asset_drafts, inv_summary = extract_stock_pack_inventory(
            evidence_id=evidence_id,
            original_filename=validated.sanitized_filename,
            original_storage_rel_path=rel_storage_path,
            data=data,
            storage=storage,
            settings=cfg,
        )
        for draft in asset_drafts:
            db.add(
                OrganizerAssetFile(
                    evidence_id=evidence_id,
                    competition_id=validated_comp_id,
                    relative_path=draft.relative_path,
                    filename=draft.filename,
                    storage_path=draft.storage_path,
                    sha256=draft.sha256,
                    perceptual_hash=draft.perceptual_hash,
                    mime_type=draft.mime_type,
                    detected_format=draft.detected_format,
                    size_bytes=draft.size_bytes,
                    width=draft.width,
                    height=draft.height,
                    metadata_json=draft.metadata,
                )
            )
        record.metadata_json = {
            **(record.metadata_json or {}),
            "stock_pack_inventory": inv_summary,
        }

    _append_audit_log(
        db,
        evidence_id=evidence_id,
        submission_id=record.submission_id,
        action="evidence_uploaded",
        previous_status=None,
        new_status=record.verification_status,
        note=(
            f"Uploaded immutable '{record.original_filename}' ({record.evidence_category}, "
            f"SHA-256={record.sha256[:16]}...). Awaiting explicit evaluator verification."
        ),
        details={
            "category": record.evidence_category,
            "competition_id": record.competition_id,
            "sha256": record.sha256,
            "size_bytes": record.size_bytes,
            "detected_format": record.detected_format,
            "source_type": record.source_type,
            "source_platform": record.source_platform,
        },
    )

    if linked_sub is not None:
        db.add(
            ProcessingEvent(
                submission_id=linked_sub.id,
                stage="organizer_evidence",
                event_type="evidence_uploaded",
                level="info",
                message=(
                    f"Organizer evidence '{record.original_filename}' ({record.evidence_category}) "
                    f"uploaded with status '{record.verification_status}'."
                ),
                details_json={"evidence_id": record.id, "category": record.evidence_category},
            )
        )

    db.commit()
    db.refresh(record)
    return record


def import_timestamp_evidence(
    db: Session,
    *,
    storage: StorageManager,
    filename: str,
    data: bytes,
    category: EvidenceCategory,
    competition_id: str,
    submission_id: str | None = None,
    event_name: str | None = None,
    source_platform: str | None = None,
    evaluator_notes: str = "",
    settings: Settings | None = None,
    rules_registry: RulesRegistry | None = None,
) -> tuple[OrganizerEvidence, list[OrganizerTimestampRecord], dict[str, int]]:
    """
    Import a CSV or XLSX file of official screenshot or portal submission timestamps.

    Preserves:
    - Original spreadsheet immutably with SHA-256.
    - Verbatim raw timestamps and original timezone info.
    - Strict separation between official timestamp, validator upload time, and import time.
    - Unmatched rows visible for manual reconciliation.
    """
    cfg = settings or get_settings()
    validated_comp_id = _validate_competition(competition_id, rules_registry)

    linked_sub: Submission | None = None
    if submission_id:
        linked_sub = _validate_submission_for_competition(
            db, submission_id, validated_comp_id
        )

    validated = validate_evidence_upload(
        filename=filename,
        data=data,
        category=category,
        settings=cfg,
        strict_timestamp_import=True,
    )

    existing_dup = _check_duplicate_evidence(
        db,
        competition_id=validated_comp_id,
        category=category,
        sha256=validated.sha256,
        submission_id=linked_sub.id if linked_sub else None,
    )
    if existing_dup is not None:
        _append_audit_log(
            db,
            evidence_id=existing_dup.id,
            submission_id=linked_sub.id if linked_sub else existing_dup.submission_id,
            action="duplicate_import_blocked",
            previous_status=existing_dup.verification_status,
            new_status=existing_dup.verification_status,
            note=f"Blocked duplicate timestamp import '{validated.sanitized_filename}' (SHA-256 match).",
            details={"sha256": validated.sha256},
        )
        db.commit()
        raise EvidenceDuplicateError(
            f"Duplicate timestamp import detected: identical file already imported as "
            f"evidence '{existing_dup.id}' ('{existing_dup.original_filename}').",
            existing_evidence_id=existing_dup.id,
            sha256=validated.sha256,
            competition_id=validated_comp_id,
        )

    parsed_rows = parse_timestamp_import_file(
        filename=validated.sanitized_filename,
        data=data,
        category=category,
        default_competition_id=validated_comp_id,
        default_source_platform=source_platform,
    )

    evidence_id = _new_id("evd")
    dirs = storage.ensure_evidence_directories(evidence_id)
    disk_path = write_immutable_file(dirs["original"], validated.sanitized_filename, data)
    rel_storage_path = disk_path.relative_to(storage.root).as_posix()

    now = _utc_now()
    source_type = "xlsx_import" if validated.extension == ".xlsx" else "csv_import"

    record = OrganizerEvidence(
        id=evidence_id,
        evidence_category=category.value,
        competition_id=validated_comp_id,
        event_name=(event_name or cfg.evidence_default_event_name).strip(),
        submission_id=linked_sub.id if linked_sub else None,
        participant_id=None,
        original_filename=validated.sanitized_filename,
        storage_path=rel_storage_path,
        sha256=validated.sha256,
        size_bytes=validated.size_bytes,
        mime_type=validated.mime_type,
        detected_format=validated.detected_format,
        source_type=source_type,
        source_platform=source_platform.strip() if source_platform and source_platform.strip() else None,
        imported_at=now,
        verification_status=EvidenceVerificationStatus.PENDING.value,
        evaluator_notes=(evaluator_notes or "").strip(),
        metadata_json={
            "sanitized_filename": validated.sanitized_filename,
            "import_format": validated.extension.lstrip("."),
            "immutable_original": True,
        },
    )
    db.add(record)
    db.flush()

    created_rows: list[OrganizerTimestampRecord] = []
    matched_count = 0
    unmatched_count = 0
    ambiguous_count = 0
    matched_submission_ids: set[str] = set()
    matched_participants: set[str] = set()

    for row in parsed_rows:
        match_res = attempt_auto_match_timestamp_row(
            db,
            row,
            import_competition_id=validated_comp_id,
            explicit_submission_id=linked_sub.id if linked_sub else None,
        )
        if match_res.match_status == TimestampMatchStatus.MATCHED:
            matched_count += 1
        elif match_res.match_status == TimestampMatchStatus.AMBIGUOUS:
            ambiguous_count += 1
        else:
            unmatched_count += 1

        if match_res.submission_id:
            matched_submission_ids.add(match_res.submission_id)
        if row.participant_id:
            matched_participants.add(row.participant_id)

        ts_row = OrganizerTimestampRecord(
            evidence_id=evidence_id,
            record_type=row.record_type.value,
            competition_id=row.competition_id,
            submission_id=match_res.submission_id,
            matched_file_id=match_res.matched_file_id,
            participant_id=row.participant_id,
            screenshot_identifier=row.screenshot_identifier,
            official_timestamp=row.official_timestamp,
            official_timestamp_raw=row.official_timestamp_raw,
            original_timezone=row.original_timezone,
            source_platform=row.source_platform or record.source_platform,
            source_filename=validated.sanitized_filename,
            row_number=row.row_number,
            imported_at=now,
            organizer_notes=row.organizer_notes,
            match_status=match_res.match_status.value,
            match_confidence=match_res.match_confidence,
            verification_status=match_res.verification_status.value,
            metadata_json={
                "timezone_explicit": row.timezone_explicit,
                "scheduled_slot": row.scheduled_slot,
                "warnings": row.warnings,
                "match_notes": match_res.notes,
                "extra_fields": row.extra_fields,
            },
        )
        db.add(ts_row)
        created_rows.append(ts_row)

    # Set parent evidence status honestly (never verified on import!)
    if len(matched_submission_ids) == 1 and record.submission_id is None:
        record.submission_id = next(iter(matched_submission_ids))
    if len(matched_participants) == 1:
        record.participant_id = next(iter(matched_participants))

    if ambiguous_count > 0 or any(
        r.verification_status == EvidenceVerificationStatus.REQUIRES_REVIEW.value
        for r in created_rows
    ):
        record.verification_status = EvidenceVerificationStatus.REQUIRES_REVIEW.value
    elif unmatched_count == len(created_rows):
        record.verification_status = EvidenceVerificationStatus.UNMATCHED.value
    elif matched_count == len(created_rows):
        record.verification_status = EvidenceVerificationStatus.MATCHED.value
    else:
        record.verification_status = EvidenceVerificationStatus.REQUIRES_REVIEW.value

    summary_counts = {
        "total_rows": len(created_rows),
        "matched_rows": matched_count,
        "unmatched_rows": unmatched_count,
        "ambiguous_rows": ambiguous_count,
    }
    record.metadata_json = {
        **(record.metadata_json or {}),
        "import_summary": summary_counts,
    }

    _append_audit_log(
        db,
        evidence_id=evidence_id,
        submission_id=record.submission_id,
        action=f"timestamps_{source_type}",
        previous_status=None,
        new_status=record.verification_status,
        note=(
            f"Imported {len(created_rows)} {category.value} row(s) from '{validated.sanitized_filename}': "
            f"{matched_count} matched, {unmatched_count} unmatched, {ambiguous_count} ambiguous. "
            "Records remain unverified pending evaluator confirmation."
        ),
        details={
            **summary_counts,
            "sha256": record.sha256,
            "source_platform": record.source_platform,
        },
    )

    for sid in sorted(matched_submission_ids):
        db.add(
            ProcessingEvent(
                submission_id=sid,
                stage="organizer_evidence",
                event_type="timestamp_evidence_imported",
                level="info",
                message=(
                    f"Imported organizer {category.value} from '{validated.sanitized_filename}' "
                    f"(evidence '{evidence_id}', status='{record.verification_status}')."
                ),
                details_json={"evidence_id": evidence_id, **summary_counts},
            )
        )

    db.commit()
    db.refresh(record)
    return record, created_rows, summary_counts


def associate_evidence(
    db: Session,
    *,
    evidence_id: str,
    submission_id: str | None = None,
    participant_id: str | None = None,
    timestamp_record_id: str | None = None,
    matched_file_id: str | None = None,
    note: str = "",
) -> OrganizerEvidence:
    """
    Associate an organizer evidence record (or a specific imported timestamp record) with
    a submission, participant, and/or submission file while enforcing competition isolation.
    """
    ev = db.get(OrganizerEvidence, evidence_id)
    if ev is None:
        raise EvidenceNotFoundError(evidence_id)

    target_sub: Submission | None = None
    if submission_id:
        target_sub = _validate_submission_for_competition(
            db, submission_id, ev.competition_id, evidence_id=ev.id
        )

    if matched_file_id:
        effective_sub_id = target_sub.id if target_sub else ev.submission_id
        if not effective_sub_id:
            raise EvidenceValidationError(
                "Cannot associate a matched_file_id without specifying a submission_id.",
                error_code="submission_required_for_file_match",
            )
        sf = db.get(SubmissionFile, matched_file_id)
        if sf is None or sf.submission_id != effective_sub_id:
            raise SubmissionFileNotFoundError(effective_sub_id, matched_file_id)

    prev_status = ev.verification_status

    if timestamp_record_id:
        ts_rec = db.get(OrganizerTimestampRecord, timestamp_record_id)
        if ts_rec is None or ts_rec.evidence_id != ev.id:
            raise EvidenceValidationError(
                f"Timestamp record '{timestamp_record_id}' does not belong to evidence '{ev.id}'.",
                status_code=404,
                error_code="timestamp_record_not_found",
            )
        if target_sub is not None:
            ts_rec.submission_id = target_sub.id
            ts_rec.competition_id = ev.competition_id
            ts_rec.match_status = TimestampMatchStatus.MATCHED.value
            ts_rec.match_confidence = "manual"
            if ts_rec.verification_status in (
                EvidenceVerificationStatus.UNMATCHED.value,
                EvidenceVerificationStatus.PENDING.value,
            ):
                ts_rec.verification_status = EvidenceVerificationStatus.MATCHED.value
        if participant_id is not None and participant_id.strip():
            ts_rec.participant_id = participant_id.strip()
        if matched_file_id is not None:
            ts_rec.matched_file_id = matched_file_id

        # Recompute parent status if it was unmatched
        all_rows = list(
            db.scalars(
                select(OrganizerTimestampRecord).where(
                    OrganizerTimestampRecord.evidence_id == ev.id
                )
            ).all()
        )
        if ev.verification_status not in (
            EvidenceVerificationStatus.VERIFIED.value,
            EvidenceVerificationStatus.REJECTED.value,
        ):
            unmatched_left = sum(
                1 for r in all_rows if r.match_status != TimestampMatchStatus.MATCHED.value
            )
            ev.verification_status = (
                EvidenceVerificationStatus.MATCHED.value
                if unmatched_left == 0
                else EvidenceVerificationStatus.REQUIRES_REVIEW.value
            )
        if ev.submission_id is None and target_sub is not None:
            linked_subs = {r.submission_id for r in all_rows if r.submission_id}
            if len(linked_subs) == 1:
                ev.submission_id = target_sub.id
    else:
        if target_sub is not None:
            ev.submission_id = target_sub.id
            if ev.verification_status in (
                EvidenceVerificationStatus.UNMATCHED.value,
                EvidenceVerificationStatus.PENDING.value,
            ):
                ev.verification_status = EvidenceVerificationStatus.MATCHED.value
            # Also reconcile unmatched child timestamp rows belonging to this competition when explicitly requested
            child_rows = list(
                db.scalars(
                    select(OrganizerTimestampRecord).where(
                        OrganizerTimestampRecord.evidence_id == ev.id,
                        OrganizerTimestampRecord.submission_id.is_(None),
                    )
                ).all()
            )
            for cr in child_rows:
                if cr.competition_id == ev.competition_id:
                    cr.submission_id = target_sub.id
                    cr.match_status = TimestampMatchStatus.MATCHED.value
                    cr.match_confidence = "manual"
                    if cr.verification_status in (
                        EvidenceVerificationStatus.UNMATCHED.value,
                        EvidenceVerificationStatus.PENDING.value,
                    ):
                        cr.verification_status = EvidenceVerificationStatus.MATCHED.value
        if participant_id is not None and participant_id.strip():
            ev.participant_id = participant_id.strip()

    if note and note.strip():
        ev.evaluator_notes = (
            f"{ev.evaluator_notes}\n{note.strip()}".strip()
            if ev.evaluator_notes
            else note.strip()
        )

    _append_audit_log(
        db,
        evidence_id=ev.id,
        submission_id=target_sub.id if target_sub else ev.submission_id,
        action="evidence_associated",
        previous_status=prev_status,
        new_status=ev.verification_status,
        note=(note or "").strip()
        or (
            f"Associated evidence '{ev.id}' with submission '{target_sub.id if target_sub else ev.submission_id}'"
            + (f" (timestamp record '{timestamp_record_id}')" if timestamp_record_id else "")
            + "."
        ),
        details={
            "submission_id": target_sub.id if target_sub else ev.submission_id,
            "participant_id": participant_id or ev.participant_id,
            "timestamp_record_id": timestamp_record_id,
            "matched_file_id": matched_file_id,
        },
    )

    if target_sub is not None:
        db.add(
            ProcessingEvent(
                submission_id=target_sub.id,
                stage="organizer_evidence",
                event_type="evidence_associated",
                level="info",
                message=(
                    f"Associated organizer evidence '{ev.original_filename}' ({ev.evidence_category}) "
                    f"with submission '{target_sub.id}'."
                ),
                details_json={"evidence_id": ev.id, "timestamp_record_id": timestamp_record_id},
            )
        )

    db.commit()
    db.refresh(ev)
    return ev


def update_evidence_verification(
    db: Session,
    *,
    storage: StorageManager,
    evidence_id: str,
    new_status: EvidenceVerificationStatus,
    evaluator_notes: str = "",
    timestamp_record_ids: list[str] | None = None,
) -> OrganizerEvidence:
    """
    Explicitly verify, reject, or mark organizer evidence as requires_review.
    Verifies on-disk SHA-256 integrity before transitioning to `verified`.
    Appends an immutable EvidenceAuditLog record.
    """
    allowed_targets = {
        EvidenceVerificationStatus.VERIFIED,
        EvidenceVerificationStatus.REJECTED,
        EvidenceVerificationStatus.REQUIRES_REVIEW,
    }
    if new_status not in allowed_targets:
        raise EvidenceValidationError(
            f"Verification action only supports {[s.value for s in sorted(allowed_targets, key=lambda x: x.value)]}, "
            f"got '{new_status.value}'.",
            error_code="invalid_verification_status",
        )

    ev = db.get(OrganizerEvidence, evidence_id)
    if ev is None:
        raise EvidenceNotFoundError(evidence_id)

    # Verify original file SHA-256 integrity before marking verified!
    disk_path = storage.safe_resolve_under(storage.root, ev.storage_path)
    if new_status == EvidenceVerificationStatus.VERIFIED:
        verify_stored_file_integrity(
            evidence_id=ev.id,
            disk_path=disk_path,
            expected_sha256=ev.sha256,
        )

    prev_status = ev.verification_status
    ev.verification_status = new_status.value
    if evaluator_notes and evaluator_notes.strip():
        ev.evaluator_notes = (
            f"{ev.evaluator_notes}\n{evaluator_notes.strip()}".strip()
            if ev.evaluator_notes
            else evaluator_notes.strip()
        )

    # Propagate verification status to matched timestamp records (never mark unmatched rows verified!)
    ts_stmt = select(OrganizerTimestampRecord).where(
        OrganizerTimestampRecord.evidence_id == ev.id
    )
    if timestamp_record_ids:
        ts_stmt = ts_stmt.where(OrganizerTimestampRecord.id.in_(timestamp_record_ids))
    ts_rows = list(db.scalars(ts_stmt).all())
    updated_ts_ids: list[str] = []
    skipped_unmatched_ids: list[str] = []

    for row in ts_rows:
        if (
            new_status == EvidenceVerificationStatus.VERIFIED
            and row.match_status != TimestampMatchStatus.MATCHED.value
        ):
            # Strict invariant: unmatched timestamps MUST remain unverified!
            skipped_unmatched_ids.append(row.id)
            continue
        row.verification_status = new_status.value
        updated_ts_ids.append(row.id)

    action_name = {
        EvidenceVerificationStatus.VERIFIED: "evidence_verified",
        EvidenceVerificationStatus.REJECTED: "evidence_rejected",
        EvidenceVerificationStatus.REQUIRES_REVIEW: "evidence_marked_requires_review",
    }[new_status]

    _append_audit_log(
        db,
        evidence_id=ev.id,
        submission_id=ev.submission_id,
        action=action_name,
        previous_status=prev_status,
        new_status=new_status.value,
        note=(evaluator_notes or "").strip()
        or f"Evaluator transitioned evidence '{ev.id}' from '{prev_status}' to '{new_status.value}'.",
        details={
            "sha256_integrity_verified": new_status == EvidenceVerificationStatus.VERIFIED,
            "updated_timestamp_record_ids": updated_ts_ids,
            "skipped_unmatched_timestamp_record_ids": skipped_unmatched_ids,
        },
    )

    if ev.submission_id:
        db.add(
            ProcessingEvent(
                submission_id=ev.submission_id,
                stage="organizer_evidence",
                event_type=action_name,
                level="info",
                message=(
                    f"Organizer evidence '{ev.original_filename}' ({ev.evidence_category}) "
                    f"marked '{new_status.value}'."
                ),
                details_json={"evidence_id": ev.id, "previous_status": prev_status},
            )
        )

    db.commit()
    db.refresh(ev)
    return ev


def add_evidence_note(
    db: Session,
    *,
    evidence_id: str,
    note: str,
) -> OrganizerEvidence:
    ev = db.get(OrganizerEvidence, evidence_id)
    if ev is None:
        raise EvidenceNotFoundError(evidence_id)
    cleaned = (note or "").strip()
    if not cleaned:
        raise EvidenceValidationError(
            "Evaluator note must not be empty.",
            error_code="empty_note",
        )
    ev.evaluator_notes = (
        f"{ev.evaluator_notes}\n{cleaned}".strip() if ev.evaluator_notes else cleaned
    )
    _append_audit_log(
        db,
        evidence_id=ev.id,
        submission_id=ev.submission_id,
        action="note_added",
        previous_status=ev.verification_status,
        new_status=ev.verification_status,
        note=cleaned,
        details={},
    )
    db.commit()
    db.refresh(ev)
    return ev


def log_compliance_rerun_for_submission_evidence(
    db: Session,
    *,
    submission: Submission,
    job_id: str | None = None,
    compliance_run_id: str | None = None,
) -> int:
    """Append an audit entry on every organizer evidence item in scope of a compliance rerun."""
    items = list(
        db.scalars(
            select(OrganizerEvidence).where(
                OrganizerEvidence.competition_id == submission.competition_id,
                or_(
                    OrganizerEvidence.submission_id == submission.id,
                    OrganizerEvidence.evidence_category.in_(list(COMPETITION_SCOPED_CATEGORIES)),
                ),
            )
        ).all()
    )
    # Also include evidence linked via timestamp records
    ts_ev_ids = set(
        db.scalars(
            select(OrganizerTimestampRecord.evidence_id).where(
                OrganizerTimestampRecord.submission_id == submission.id,
                OrganizerTimestampRecord.competition_id == submission.competition_id,
            )
        ).all()
    )
    seen_ids = {i.id for i in items}
    for eid in ts_ev_ids - seen_ids:
        extra_ev = db.get(OrganizerEvidence, eid)
        if extra_ev is not None:
            items.append(extra_ev)

    for ev in items:
        _append_audit_log(
            db,
            evidence_id=ev.id,
            submission_id=submission.id,
            action="compliance_rerun_triggered",
            previous_status=ev.verification_status,
            new_status=ev.verification_status,
            note=f"Compliance evaluation rerun triggered for submission '{submission.id}'.",
            details={"job_id": job_id, "compliance_run_id": compliance_run_id},
        )
    return len(items)


def get_submission_organizer_evidence_bundle(
    db: Session,
    *,
    submission: Submission,
    storage: StorageManager | None = None,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """
    Build the complete submission-scoped organizer evidence overview:
    - linked evidence items (submission-scoped + competition-scoped reference assets)
    - linked timestamp records (strictly same competition)
    - unmatched evidence & timestamp records in the same competition
    - missing evidence checklist driven by COMPETITION_EVIDENCE_REQUIREMENTS
    - stock pack exact SHA-256 vs visual similarity matches
    - base animation side-by-side comparison records
    """
    comp_id = submission.competition_id

    # Submission-linked + competition-level reference evidence (strict competition isolation!)
    direct_items = list(
        db.scalars(
            select(OrganizerEvidence)
            .where(
                OrganizerEvidence.competition_id == comp_id,
                or_(
                    OrganizerEvidence.submission_id == submission.id,
                    OrganizerEvidence.evidence_category.in_(list(COMPETITION_SCOPED_CATEGORIES)),
                ),
            )
            .order_by(OrganizerEvidence.created_at.desc())
        ).all()
    )

    linked_ts_rows = list(
        db.scalars(
            select(OrganizerTimestampRecord)
            .where(
                OrganizerTimestampRecord.competition_id == comp_id,
                OrganizerTimestampRecord.submission_id == submission.id,
            )
            .order_by(OrganizerTimestampRecord.official_timestamp.asc().nulls_last(), OrganizerTimestampRecord.row_number.asc())
        ).all()
    )

    seen_ids = {ev.id for ev in direct_items}
    for row in linked_ts_rows:
        if row.evidence_id not in seen_ids:
            parent = db.get(OrganizerEvidence, row.evidence_id)
            if parent is not None and parent.competition_id == comp_id:
                direct_items.append(parent)
                seen_ids.add(parent.id)

    unmatched_comp_evidence_count = (
        db.scalar(
            select(func.count(OrganizerEvidence.id)).where(
                OrganizerEvidence.competition_id == comp_id,
                OrganizerEvidence.verification_status == EvidenceVerificationStatus.UNMATCHED.value,
            )
        )
        or 0
    )
    unmatched_comp_ts_count = (
        db.scalar(
            select(func.count(OrganizerTimestampRecord.id)).where(
                OrganizerTimestampRecord.competition_id == comp_id,
                OrganizerTimestampRecord.match_status != TimestampMatchStatus.MATCHED.value,
            )
        )
        or 0
    )

    # Evaluate missing vs present vs verified per competition requirement
    reqs = COMPETITION_EVIDENCE_REQUIREMENTS.get(comp_id, [])
    requirements_status: list[dict[str, Any]] = []
    missing_categories: list[str] = []

    for req in reqs:
        cat = req["category"]
        if cat in (
            EvidenceCategory.SCREENSHOT_TIMESTAMPS.value,
            EvidenceCategory.PORTAL_SUBMISSION_TIMESTAMPS.value,
        ):
            expected_rec_type = (
                "screenshot_timestamp"
                if cat == EvidenceCategory.SCREENSHOT_TIMESTAMPS.value
                else "portal_submission_timestamp"
            )
            matching_ts = [r for r in linked_ts_rows if r.record_type == expected_rec_type]
            verified_ts = [
                r
                for r in matching_ts
                if r.verification_status == EvidenceVerificationStatus.VERIFIED.value
            ]
            # Also check direct uploaded non-tabular evidence in this category
            matching_ev = [
                e
                for e in direct_items
                if e.evidence_category == cat
                and e.verification_status != EvidenceVerificationStatus.REJECTED.value
            ]
            verified_ev = [
                e
                for e in matching_ev
                if e.verification_status == EvidenceVerificationStatus.VERIFIED.value
            ]
            if verified_ts or verified_ev:
                req_state = "verified"
            elif matching_ts or matching_ev:
                req_state = "present_unverified"
            else:
                req_state = "missing"
                missing_categories.append(cat)

            requirements_status.append(
                {
                    **req,
                    "status": req_state,
                    "linked_evidence_count": len(matching_ev),
                    "linked_record_count": len(matching_ts),
                    "verified_count": len(verified_ts) or len(verified_ev),
                }
            )
        else:
            matching_ev = [
                e
                for e in direct_items
                if e.evidence_category == cat
                and e.verification_status != EvidenceVerificationStatus.REJECTED.value
            ]
            verified_ev = [
                e
                for e in matching_ev
                if e.verification_status == EvidenceVerificationStatus.VERIFIED.value
            ]
            if verified_ev:
                req_state = "verified"
            elif matching_ev:
                req_state = "present_unverified"
            else:
                req_state = "missing"
                missing_categories.append(cat)

            requirements_status.append(
                {
                    **req,
                    "status": req_state,
                    "linked_evidence_count": len(matching_ev),
                    "linked_record_count": 0,
                    "verified_count": len(verified_ev),
                }
            )

    stock_matches: StockPackMatchSummary = match_submission_against_stock_packs(
        db,
        submission_id=submission.id,
        competition_id=comp_id,
        settings=settings,
    )
    base_comparisons: list[BaseAnimationComparisonItem] = build_base_animation_comparisons(
        db,
        competition_id=comp_id,
        submission_id=submission.id,
        storage=storage,
    )

    return {
        "evidence_items": direct_items,
        "timestamp_records": linked_ts_rows,
        "requirements_status": requirements_status,
        "missing_categories": missing_categories,
        "unmatched_competition_evidence_count": int(unmatched_comp_evidence_count),
        "unmatched_competition_timestamp_records_count": int(unmatched_comp_ts_count),
        "stock_pack_matches": stock_matches,
        "base_animation_comparisons": base_comparisons,
    }


def resolve_evidence_download_path(
    *,
    storage: StorageManager,
    evidence: OrganizerEvidence,
    verify_integrity: bool = True,
) -> Path:
    """Safely resolve and verify on-disk integrity for an immutable original evidence file."""
    disk_path = storage.safe_resolve_under(storage.root, evidence.storage_path)
    if verify_integrity:
        verify_stored_file_integrity(
            evidence_id=evidence.id,
            disk_path=disk_path,
            expected_sha256=evidence.sha256,
        )
    return disk_path
