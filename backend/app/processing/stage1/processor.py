from datetime import datetime, timezone
import logging
from pathlib import Path, PurePosixPath
import shutil
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.exceptions import ArchiveSecurityError
from app.core.storage import StorageManager
from app.models.submission import (
    DetectionStatus,
    FileOperation,
    FileProcessingOutcome,
    ProcessingEvent,
    Submission,
    SubmissionFile,
    SubmissionStatus,
    UploadMode,
)
from app.processing.classification.deliverable_classifier import DeliverableClassifier
from app.processing.conversion.base import ConversionRequest
from app.processing.conversion.registry import ConverterRegistry
from app.processing.ingestion.archive_extractor import (
    ExtractionResult,
    SecureArchiveExtractor,
)
from app.processing.inspection.file_inspector import FileInspector, InspectedFile
from app.processing.stage1.manifest import build_stage1_manifest
from app.processing.stage1.validator import Stage1FormatValidator
from app.rules.registry import RulesRegistry, get_rules_registry

logger = logging.getLogger(__name__)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _unique_stage1_path(stage1_dir: Path, relative_posix: str) -> tuple[Path, str]:
    """Ensure no two processed outputs collide inside stage1_dir."""
    posix = PurePosixPath(relative_posix)
    candidate_rel = posix.as_posix()
    candidate = stage1_dir / candidate_rel
    if not candidate.exists():
        return candidate, candidate_rel
    counter = 2
    while True:
        new_name = f"{posix.stem}__converted{counter}{posix.suffix}"
        new_rel = (posix.parent / new_name).as_posix() if str(posix.parent) != "." else new_name
        candidate = stage1_dir / new_rel
        if not candidate.exists():
            return candidate, new_rel
        counter += 1


class Stage1Processor:
    """
    End-to-end orchestrator for Stage 1:
    Safe Extraction -> File Inventory -> Signature Detection ->
    Rules Evaluation -> Genuine Format Conversion -> Output Verification -> Persistence.
    """

    def __init__(
        self,
        *,
        storage: StorageManager,
        rules_registry: RulesRegistry | None = None,
        settings: Settings | None = None,
    ) -> None:
        self.storage = storage
        self.settings = settings or get_settings()
        self.rules_registry = rules_registry or get_rules_registry()
        self.extractor = SecureArchiveExtractor(self.storage, self.settings)
        self.inspector = FileInspector()
        self.converter_registry = ConverterRegistry(self.settings)
        self.validator = Stage1FormatValidator(
            rules_registry=self.rules_registry,
            converter_registry=self.converter_registry,
            classifier=DeliverableClassifier(),
        )

    def process_submission(self, db: Session, submission_id: str) -> Submission:
        submission = db.get(Submission, submission_id)
        if submission is None:
            raise ValueError(f"Submission '{submission_id}' not found in database.")

        dirs = self.storage.ensure_submission_directories(submission_id)
        original_dir = dirs["original"]
        stage1_dir = dirs["stage1"]
        reports_dir = dirs["reports"]
        temp_dir = dirs["temp"]
        extracted_dir = temp_dir / "extracted"
        failed_dir = temp_dir / "failed_conversions"

        submission.started_at = _utc_now()
        submission.error_message = None
        submission.status = SubmissionStatus.EXTRACTING.value
        submission.current_stage = "stage1"
        submission.current_operation = "Preparing submission for Stage 1 extraction"
        self._record_event(
            db,
            submission_id,
            "stage1_started",
            f"Started Stage 1 processing for competition '{submission.competition_id}'.",
        )
        db.commit()

        try:
            # --- Step 1: Safe Extraction (for ZIP uploads) or direct original scan ---
            ignored_os_files: list[str] = []
            extraction_meta: dict[str, Any] = {}

            if submission.upload_mode == UploadMode.ZIP.value:
                archives = sorted(p for p in original_dir.iterdir() if p.is_file())
                if not archives:
                    return self._fail_submission(
                        db,
                        submission,
                        "Uploaded ZIP archive is missing from original storage.",
                        "archive_missing",
                    )
                primary_zip = archives[0]
                submission.current_operation = f"Safely extracting archive '{primary_zip.name}'"
                db.commit()

                if extracted_dir.exists():
                    shutil.rmtree(extracted_dir, ignore_errors=True)
                extracted_dir.mkdir(parents=True, exist_ok=True)

                try:
                    ext_res: ExtractionResult = self.extractor.extract_zip(
                        primary_zip, extracted_dir
                    )
                except ArchiveSecurityError as sec_err:
                    # Record rejection operation & event while keeping original archive intact
                    db.add(
                        FileOperation(
                            submission_id=submission.id,
                            file_id=None,
                            stage="stage1",
                            operation_type="archive_extract_rejected",
                            original_filename=primary_zip.name,
                            resulting_filename=None,
                            source_format="zip",
                            target_format=None,
                            success=False,
                            explanation=sec_err.message,
                            details_json={
                                "error_code": sec_err.error_code,
                                "details": sec_err.details,
                            },
                        )
                    )
                    return self._fail_submission(
                        db,
                        submission,
                        sec_err.message,
                        sec_err.error_code,
                        details=sec_err.details,
                    )

                ignored_os_files.extend(ext_res.ignored_os_files)
                extraction_meta = {
                    "extracted_file_count": len(ext_res.extracted_files),
                    "total_extracted_bytes": ext_res.total_extracted_bytes,
                    "ignored_os_files_count": len(ext_res.ignored_os_files),
                    "nested_archives_detected": ext_res.nested_archives_detected,
                    "nested_archives_extracted": ext_res.nested_archives_extracted,
                    "duplicate_paths_renamed": ext_res.duplicate_paths_renamed,
                    "max_archive_depth_reached": ext_res.max_depth_reached,
                }
                db.add(
                    FileOperation(
                        submission_id=submission.id,
                        file_id=None,
                        stage="stage1",
                        operation_type="archive_extract",
                        original_filename=primary_zip.name,
                        resulting_filename=None,
                        source_format="zip",
                        target_format=None,
                        success=True,
                        explanation=(
                            f"Safely extracted {len(ext_res.extracted_files)} file(s) "
                            f"({ext_res.total_extracted_bytes} bytes); ignored "
                            f"{len(ext_res.ignored_os_files)} OS metadata file(s)."
                        ),
                        details_json=extraction_meta,
                    )
                )
                self._record_event(
                    db,
                    submission.id,
                    "extraction_completed",
                    (
                        f"Extracted {len(ext_res.extracted_files)} files from '{primary_zip.name}' "
                        f"(ignored {len(ext_res.ignored_os_files)} OS metadata entries)."
                    ),
                    details=extraction_meta,
                )
                inspection_root = extracted_dir
            else:
                self._record_event(
                    db,
                    submission.id,
                    "extraction_skipped",
                    f"Direct {submission.upload_mode} upload — reading immutable originals without archive extraction.",
                )
                inspection_root = original_dir

            # --- Step 2: Recursive File Inventory & Magic Signature Detection ---
            submission.status = SubmissionStatus.INSPECTING.value
            submission.current_operation = "Inspecting files and verifying file signatures"
            db.commit()

            inspected_files, extra_os_ignored = self.inspector.inspect_directory(
                inspection_root
            )
            ignored_os_files.extend(extra_os_ignored)

            if not inspected_files:
                return self._fail_submission(
                    db,
                    submission,
                    "Submission contains no inspectable files after ignoring OS metadata.",
                    "empty_submission_content",
                    details={"ignored_os_files": ignored_os_files},
                )

            submission.total_files = len(inspected_files)
            submission.ignored_os_files = len(ignored_os_files)
            merged_meta = dict(submission.metadata_json or {})
            merged_meta["extraction"] = extraction_meta
            merged_meta["ignored_os_files"] = ignored_os_files
            submission.metadata_json = merged_meta

            self._record_event(
                db,
                submission.id,
                "inventory_completed",
                f"Inventoried and signature-inspected {len(inspected_files)} file(s).",
                details={"total_files": len(inspected_files), "ignored_os_files": len(ignored_os_files)},
            )
            db.commit()

            # Clean stage1 output dir before writing fresh Stage 1 artifacts
            if stage1_dir.exists():
                shutil.rmtree(stage1_dir, ignore_errors=True)
            stage1_dir.mkdir(parents=True, exist_ok=True)

            # --- Step 3: Rule Evaluation, Conversion & Output Signature Verification ---
            submission.status = SubmissionStatus.CONVERTING.value
            submission.current_operation = "Evaluating rules and converting non-compliant files"
            db.commit()

            compliant_count = 0
            converted_count = 0
            failed_conv_count = 0
            manual_review_count = 0
            unspecified_count = 0

            created_files: list[SubmissionFile] = []

            for idx, inspected in enumerate(inspected_files, start=1):
                submission.current_operation = (
                    f"Processing ({idx}/{len(inspected_files)}): {inspected.filename}"
                )

                decision = self.validator.evaluate(submission.competition_id, inspected)
                file_rec = self._create_file_record(submission.id, inspected, decision)
                db.add(file_rec)
                db.flush()  # Assign file_rec.id for foreign-keyed operations

                # Record inspection operation
                db.add(
                    FileOperation(
                        submission_id=submission.id,
                        file_id=file_rec.id,
                        stage="stage1",
                        operation_type="inspect",
                        original_filename=inspected.filename,
                        resulting_filename=inspected.filename,
                        source_format=inspected.detected_format,
                        target_format=None,
                        source_sha256=inspected.sha256,
                        resulting_sha256=inspected.sha256,
                        success=inspected.detection_status != DetectionStatus.CORRUPTED,
                        explanation=(
                            f"Detected format '{inspected.detected_format}' (MIME: {inspected.mime_type}, "
                            f"status: {inspected.detection_status.value}). Deliverable: "
                            f"{decision.classification.deliverable_id} ({decision.classification.confidence})."
                        ),
                        details_json={
                            "detection_status": inspected.detection_status.value,
                            "magic_description": inspected.magic_description,
                            "deliverable_rationale": decision.classification.rationale,
                            "technical_metadata": inspected.technical_metadata,
                        },
                    )
                )

                if inspected.detection_status == DetectionStatus.EXTENSION_MISMATCH:
                    db.add(
                        FileOperation(
                            submission_id=submission.id,
                            file_id=file_rec.id,
                            stage="stage1",
                            operation_type="mismatch_detected",
                            original_filename=inspected.filename,
                            resulting_filename=None,
                            source_format=inspected.original_extension or "none",
                            target_format=inspected.detected_format,
                            source_sha256=inspected.sha256,
                            success=False,
                            explanation=decision.reason,
                            details_json={
                                "declared_extension": inspected.original_extension,
                                "actual_format": inspected.detected_format,
                                "mime_type": inspected.mime_type,
                            },
                        )
                    )

                # Execute conversion or preserve unchanged
                if decision.should_convert and decision.target_format and decision.target_extension:
                    self._execute_conversion_and_verify(
                        db=db,
                        submission_id=submission.id,
                        file_rec=file_rec,
                        inspected=inspected,
                        target_format=decision.target_format,
                        target_extension=decision.target_extension,
                        stage1_dir=stage1_dir,
                        failed_dir=failed_dir,
                    )
                elif decision.copy_unchanged_to_stage1:
                    self._copy_unchanged_to_stage1(
                        db=db,
                        submission_id=submission.id,
                        file_rec=file_rec,
                        inspected=inspected,
                        decision_reason=decision.reason,
                        stage1_dir=stage1_dir,
                    )
                else:
                    # Corrupted or explicitly prohibited: omit from clean processed directory, record skip
                    file_rec.included_in_download = False
                    db.add(
                        FileOperation(
                            submission_id=submission.id,
                            file_id=file_rec.id,
                            stage="stage1",
                            operation_type="skip_excluded",
                            original_filename=inspected.filename,
                            resulting_filename=None,
                            source_format=inspected.detected_format,
                            target_format=None,
                            source_sha256=inspected.sha256,
                            success=False,
                            explanation=decision.reason,
                            details_json={"processing_status": file_rec.processing_status},
                        )
                    )

                # Tally summary counters
                tags = set(file_rec.outcome_tags or [])
                status_val = file_rec.processing_status
                if status_val == FileProcessingOutcome.EXPLICITLY_PERMITTED.value:
                    compliant_count += 1
                elif status_val == FileProcessingOutcome.CONVERSION_SUCCESSFUL.value:
                    converted_count += 1
                elif status_val == FileProcessingOutcome.CONVERSION_FAILED.value:
                    failed_conv_count += 1
                    manual_review_count += 1
                elif status_val == FileProcessingOutcome.UNSPECIFIED.value:
                    unspecified_count += 1
                    manual_review_count += 1
                else:
                    if FileProcessingOutcome.UNSPECIFIED.value in tags:
                        unspecified_count += 1
                    manual_review_count += 1

                submission.processed_files = idx
                submission.compliant_files = compliant_count
                submission.converted_files = converted_count
                submission.failed_conversions = failed_conv_count
                submission.manual_review_files = manual_review_count
                submission.unspecified_files = unspecified_count
                created_files.append(file_rec)
                db.commit()

            # --- Step 4: Final Validation & Manifest Persistence ---
            submission.status = SubmissionStatus.VALIDATING.value
            submission.current_operation = "Generating Stage 1 processing manifest"
            db.commit()

            manifest_data = build_stage1_manifest(submission, created_files)
            reports_dir.mkdir(parents=True, exist_ok=True)
            import json
            (reports_dir / "stage1_processing_manifest.json").write_text(
                json.dumps(manifest_data, indent=2), encoding="utf-8"
            )

            has_warnings = (
                failed_conv_count > 0
                or manual_review_count > 0
                or unspecified_count > 0
                or any(
                    f.detection_status
                    in (DetectionStatus.EXTENSION_MISMATCH.value, DetectionStatus.CORRUPTED.value)
                    for f in created_files
                )
            )
            submission.status = (
                SubmissionStatus.COMPLETED_WITH_WARNINGS.value
                if has_warnings
                else SubmissionStatus.COMPLETED.value
            )
            submission.current_operation = "Stage 1 complete"
            submission.completed_at = _utc_now()

            self._record_event(
                db,
                submission.id,
                "stage1_completed",
                (
                    f"Stage 1 finished ({submission.status}): {len(created_files)} inspected, "
                    f"{compliant_count} compliant, {converted_count} converted, "
                    f"{failed_conv_count} failed, {manual_review_count} requiring manual review."
                ),
                level="warning" if has_warnings else "info",
                details={
                    "total_files": len(created_files),
                    "compliant_files": compliant_count,
                    "converted_files": converted_count,
                    "failed_conversions": failed_conv_count,
                    "unspecified_files": unspecified_count,
                    "manual_review_files": manual_review_count,
                },
            )
            db.commit()
            db.refresh(submission)
            return submission

        except Exception as exc:
            logger.exception(
                "Unhandled exception during Stage 1 processing",
                extra={"submission_id": submission_id},
            )
            return self._fail_submission(
                db,
                submission,
                f"Stage 1 processing failed unexpectedly: {exc.__class__.__name__}: {exc}",
                "stage1_internal_error",
            )

    def _create_file_record(
        self,
        submission_id: str,
        inspected: InspectedFile,
        decision,
    ) -> SubmissionFile:
        return SubmissionFile(
            submission_id=submission_id,
            original_path=inspected.relative_path,
            original_filename=inspected.filename,
            original_extension=inspected.original_extension,
            detected_format=inspected.detected_format,
            detected_extension=inspected.detected_extension,
            mime_type=inspected.mime_type,
            magic_description=inspected.magic_description,
            file_category=inspected.file_category,
            detection_status=inspected.detection_status.value,
            size_bytes=inspected.size_bytes,
            sha256=inspected.sha256,
            deliverable_category=decision.classification.deliverable_id,
            deliverable_name=decision.classification.deliverable_name,
            deliverable_confidence=decision.classification.confidence,
            required_format=decision.required_format_display,
            rule_policy_status=decision.rule_policy_status,
            processing_status=decision.primary_outcome.value,
            outcome_tags=list(decision.outcome_tags),
            action_taken=decision.action_summary,
            reason=decision.reason,
            included_in_download=False,
            metadata_json={
                "technical": inspected.technical_metadata,
                "deliverable_rationale": decision.classification.rationale,
                "provenance_rule_number": decision.provenance_rule_number,
                "provenance_page": decision.provenance_page,
            },
        )

    def _execute_conversion_and_verify(
        self,
        *,
        db: Session,
        submission_id: str,
        file_rec: SubmissionFile,
        inspected: InspectedFile,
        target_format: str,
        target_extension: str,
        stage1_dir: Path,
        failed_dir: Path,
    ) -> None:
        orig_posix = PurePosixPath(inspected.relative_path)
        new_name = f"{orig_posix.stem}{target_extension}"
        desired_rel = (
            (orig_posix.parent / new_name).as_posix()
            if str(orig_posix.parent) != "."
            else new_name
        )
        target_disk_path, actual_rel = _unique_stage1_path(stage1_dir, desired_rel)

        conv_req = ConversionRequest(
            source_path=inspected.absolute_path,
            target_path=target_disk_path,
            source_format=inspected.detected_format,
            target_format=target_format,
            failed_artifacts_dir=failed_dir,
        )
        conv_res = self.converter_registry.convert(conv_req)

        if not conv_res.success or not conv_res.output_path or not conv_res.output_path.is_file():
            file_rec.processing_status = FileProcessingOutcome.CONVERSION_FAILED.value
            tags = [
                t
                for t in (file_rec.outcome_tags or [])
                if t != FileProcessingOutcome.CONVERSION_REQUIRED.value
            ]
            for tag in (
                FileProcessingOutcome.CONVERSION_FAILED.value,
                FileProcessingOutcome.MANUAL_REVIEW_REQUIRED.value,
            ):
                if tag not in tags:
                    tags.append(tag)
            file_rec.outcome_tags = tags
            file_rec.action_taken = f"Conversion failed ({inspected.detected_format.upper()} -> {target_format.upper()})"
            file_rec.reason = conv_res.error_message or "Conversion failed."
            file_rec.included_in_download = False
            db.add(
                FileOperation(
                    submission_id=submission_id,
                    file_id=file_rec.id,
                    stage="stage1",
                    operation_type="conversion_failed",
                    original_filename=inspected.filename,
                    resulting_filename=None,
                    source_format=inspected.detected_format,
                    target_format=target_format,
                    source_sha256=inspected.sha256,
                    resulting_sha256=None,
                    success=False,
                    explanation=file_rec.reason,
                    details_json={
                        "converter": conv_res.converter_name,
                        "failed_artifact_path": str(conv_res.failed_artifact_path)
                        if conv_res.failed_artifact_path
                        else None,
                    },
                )
            )
            return

        # Verify converted output signature and structural validity!
        verified = self.inspector.inspect_file(conv_res.output_path, stage1_dir)
        if (
            verified.detection_status == DetectionStatus.CORRUPTED
            or verified.detected_format != target_format
        ):
            failed_dir.mkdir(parents=True, exist_ok=True)
            preserved_failed = failed_dir / conv_res.output_path.name
            shutil.move(str(conv_res.output_path), str(preserved_failed))

            err_msg = (
                f"Converted output failed signature verification: expected '{target_format}', "
                f"got '{verified.detected_format}' ({verified.detection_status.value})."
            )
            file_rec.processing_status = FileProcessingOutcome.CONVERSION_FAILED.value
            tags = [
                t
                for t in (file_rec.outcome_tags or [])
                if t != FileProcessingOutcome.CONVERSION_REQUIRED.value
            ]
            for tag in (
                FileProcessingOutcome.CONVERSION_FAILED.value,
                FileProcessingOutcome.MANUAL_REVIEW_REQUIRED.value,
            ):
                if tag not in tags:
                    tags.append(tag)
            file_rec.outcome_tags = tags
            file_rec.action_taken = "Conversion output failed verification — flagged for manual review"
            file_rec.reason = err_msg
            file_rec.included_in_download = False
            db.add(
                FileOperation(
                    submission_id=submission_id,
                    file_id=file_rec.id,
                    stage="stage1",
                    operation_type="conversion_verification_failed",
                    original_filename=inspected.filename,
                    resulting_filename=None,
                    source_format=inspected.detected_format,
                    target_format=target_format,
                    source_sha256=inspected.sha256,
                    resulting_sha256=None,
                    success=False,
                    explanation=err_msg,
                    details_json={
                        "converter": conv_res.converter_name,
                        "preserved_failed_artifact": str(preserved_failed),
                    },
                )
            )
            return

        # Genuine conversion succeeded and passed signature verification!
        file_rec.processing_status = FileProcessingOutcome.CONVERSION_SUCCESSFUL.value
        tags = [
            t
            for t in (file_rec.outcome_tags or [])
            if t != FileProcessingOutcome.CONVERSION_REQUIRED.value
        ]
        if FileProcessingOutcome.CONVERSION_SUCCESSFUL.value not in tags:
            tags.append(FileProcessingOutcome.CONVERSION_SUCCESSFUL.value)
        file_rec.outcome_tags = tags
        file_rec.processed_path = actual_rel
        file_rec.processed_filename = Path(actual_rel).name
        file_rec.processed_format = verified.detected_format
        file_rec.processed_size_bytes = verified.size_bytes
        file_rec.processed_sha256 = verified.sha256
        file_rec.included_in_download = True

        composite_note = ""
        if conv_res.details.get("transparency_composited"):
            bg = conv_res.details.get("composite_background", "#FFFFFF")
            composite_note = f" (transparency composited onto {bg})"
        file_rec.action_taken = (
            f"Converted {inspected.detected_format.upper()} -> {target_format.upper()} "
            f"as {file_rec.processed_filename}{composite_note}"
        )
        meta = dict(file_rec.metadata_json or {})
        meta["conversion"] = {
            "converter": conv_res.converter_name,
            "details": conv_res.details,
            "verified_mime": verified.mime_type,
            "verified_technical": verified.technical_metadata,
        }
        file_rec.metadata_json = meta

        db.add(
            FileOperation(
                submission_id=submission_id,
                file_id=file_rec.id,
                stage="stage1",
                operation_type="convert_format",
                original_filename=inspected.filename,
                resulting_filename=file_rec.processed_filename,
                source_format=inspected.detected_format,
                target_format=target_format,
                source_sha256=inspected.sha256,
                resulting_sha256=verified.sha256,
                success=True,
                explanation=(
                    f"Converted '{inspected.filename}' ({inspected.detected_format.upper()}) "
                    f"to '{file_rec.processed_filename}' ({target_format.upper()}) via "
                    f"{conv_res.converter_name}{composite_note}. Output signature verified."
                ),
                details_json=conv_res.details,
            )
        )

    def _copy_unchanged_to_stage1(
        self,
        *,
        db: Session,
        submission_id: str,
        file_rec: SubmissionFile,
        inspected: InspectedFile,
        decision_reason: str,
        stage1_dir: Path,
    ) -> None:
        dest_disk_path, actual_rel = _unique_stage1_path(stage1_dir, inspected.relative_path)
        dest_disk_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(inspected.absolute_path, dest_disk_path)

        file_rec.processed_path = actual_rel
        file_rec.processed_filename = Path(actual_rel).name
        file_rec.processed_format = inspected.detected_format
        file_rec.processed_size_bytes = inspected.size_bytes
        file_rec.processed_sha256 = inspected.sha256
        file_rec.included_in_download = True

        op_type = (
            "copy_compliant"
            if file_rec.processing_status == FileProcessingOutcome.EXPLICITLY_PERMITTED.value
            else "skip_unchanged"
        )
        db.add(
            FileOperation(
                submission_id=submission_id,
                file_id=file_rec.id,
                stage="stage1",
                operation_type=op_type,
                original_filename=inspected.filename,
                resulting_filename=file_rec.processed_filename,
                source_format=inspected.detected_format,
                target_format=inspected.detected_format,
                source_sha256=inspected.sha256,
                resulting_sha256=inspected.sha256,
                success=True,
                explanation=decision_reason,
                details_json={"processing_status": file_rec.processing_status},
            )
        )

    def _fail_submission(
        self,
        db: Session,
        submission: Submission,
        message: str,
        event_code: str,
        details: Any | None = None,
    ) -> Submission:
        submission.status = SubmissionStatus.FAILED.value
        submission.current_operation = f"Failed: {event_code}"
        submission.error_message = message
        submission.completed_at = _utc_now()
        self._record_event(
            db,
            submission.id,
            event_code,
            message,
            level="error",
            details={"details": details} if details is not None else {},
        )
        db.commit()
        db.refresh(submission)
        return submission

    @staticmethod
    def _record_event(
        db: Session,
        submission_id: str,
        event_type: str,
        message: str,
        *,
        level: str = "info",
        details: dict[str, Any] | None = None,
    ) -> None:
        db.add(
            ProcessingEvent(
                submission_id=submission_id,
                stage="stage1",
                event_type=event_type,
                level=level,
                message=message,
                details_json=details or {},
            )
        )
