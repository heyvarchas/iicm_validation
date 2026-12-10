from datetime import datetime, timezone
import json
import logging
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.storage import StorageManager
from app.models.stage2 import (
    ExtractedImage,
    FileRenameOperation,
    ImageSourceCandidate,
    ImageSourceSearchJob,
    Stage2Run,
    Stage2Status,
)
from app.models.submission import (
    DetectionStatus,
    ProcessingEvent,
    Submission,
    SubmissionFile,
    SubmissionStatus,
)
from app.processing.image_extraction.pipeline import (
    ExtractionFileInput,
    ImageExtractionPipeline,
)
from app.processing.image_source_discovery.base import ReverseImageSearchProvider
from app.processing.image_source_discovery.service import ImageSourceDiscoveryService
from app.processing.naming_convention.audit import persist_rename_audit
from app.processing.naming_convention.config import NamingConventionConfig
from app.processing.naming_convention.renamer import RenameCandidateInput, Stage2Renamer
from app.processing.stage2.manifest import (
    STAGE2_MANIFEST_FILENAME,
    build_stage2_manifest,
)

logger = logging.getLogger(__name__)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class Stage2Processor:
    """
    End-to-end Stage 2 orchestrator:
    1. Naming Convention Validation & Idempotent Automated Renaming
    2. Modular Image Extraction & Cryptographic/Perceptual Deduplication
    3. Reverse Image Search & Transparent Confidence Ranking
    4. Updated Stage 2 Audit Manifest & Download Package Preparation
    """

    def __init__(
        self,
        *,
        storage: StorageManager,
        settings: Settings | None = None,
        provider: ReverseImageSearchProvider | None = None,
    ) -> None:
        self.storage = storage
        self.settings = settings or get_settings()
        self.naming_config = NamingConventionConfig(self.settings)
        self.renamer = Stage2Renamer(storage=self.storage, config=self.naming_config)
        self.image_pipeline = ImageExtractionPipeline(
            storage=self.storage,
            settings=self.settings,
        )
        self.source_discovery = ImageSourceDiscoveryService(
            storage=self.storage,
            settings=self.settings,
            provider=provider,
        )

    def process_submission(
        self,
        db: Session,
        submission_id: str,
        *,
        job_id: str | None = None,
    ) -> Stage2Run:
        submission = db.get(Submission, submission_id)
        if submission is None:
            raise ValueError(f"Submission '{submission_id}' not found in database.")

        if submission.status not in (
            SubmissionStatus.COMPLETED.value,
            SubmissionStatus.COMPLETED_WITH_WARNINGS.value,
        ):
            raise ValueError(
                f"Stage 2 requires Stage 1 to complete first; current status is '{submission.status}'."
            )

        dirs = self.storage.ensure_submission_directories(submission_id)
        stage1_dir = dirs["stage1"]
        stage2_dir = dirs["stage2"]
        reports_dir = dirs["reports"]

        # Check previous Stage 2 runs for run_number, temporary IIT code reuse, and idempotent re-run
        prev_run = db.scalars(
            select(Stage2Run)
            .where(Stage2Run.submission_id == submission_id)
            .order_by(Stage2Run.run_number.desc())
            .limit(1)
        ).first()
        next_run_number = (prev_run.run_number + 1) if prev_run else 1

        meta = dict(submission.metadata_json or {})
        existing_temp_code: str | None = meta.get("stage2_temporary_iit_code")
        if not existing_temp_code and prev_run and prev_run.is_temporary_iit_code:
            existing_temp_code = prev_run.iit_code

        event_code = self.naming_config.get_event_code(submission.competition_id)
        iit_assignment = self.naming_config.resolve_iit_code(
            submission.competition_id,
            existing_temporary_code=existing_temp_code,
        )

        # Persist temporary IIT code on submission metadata so every run/file shares one code
        if iit_assignment.is_temporary:
            meta["stage2_temporary_iit_code"] = iit_assignment.iit_code
        meta["stage2_iit_code"] = iit_assignment.iit_code
        meta["stage2_is_temporary_iit_code"] = iit_assignment.is_temporary
        meta["stage2_event_code"] = event_code
        submission.metadata_json = meta

        stage2_run = Stage2Run(
            submission_id=submission.id,
            run_number=next_run_number,
            status=Stage2Status.RENAMING.value,
            current_operation="Validating filenames and applying official naming convention",
            job_id=job_id,
            competition_id=submission.competition_id,
            event_code=event_code,
            iit_code=iit_assignment.iit_code,
            is_temporary_iit_code=iit_assignment.is_temporary,
            iit_code_source=iit_assignment.source,
            iit_code_note=iit_assignment.note,
            stage2_storage_path=str(stage2_dir.relative_to(self.storage.root).as_posix()),
            started_at=_utc_now(),
        )
        db.add(stage2_run)
        db.flush()

        submission.current_stage = "stage2"
        submission.current_operation = "Stage 2: Validating naming conventions"
        self._record_event(
            db,
            submission.id,
            "stage2_started",
            (
                f"Started Stage 2 run #{next_run_number} for '{submission.competition_id}' "
                f"(prefix '{iit_assignment.iit_code}_{event_code}_', "
                f"temporary_iit_code={iit_assignment.is_temporary})."
            ),
            level="warning" if iit_assignment.is_temporary else "info",
            details={
                "stage2_run_id": stage2_run.id,
                "run_number": next_run_number,
                "event_code": event_code,
                "iit_code": iit_assignment.iit_code,
                "is_temporary_iit_code": iit_assignment.is_temporary,
                "iit_code_source": iit_assignment.source,
            },
        )
        db.commit()

        try:
            files = list(
                db.scalars(
                    select(SubmissionFile)
                    .where(SubmissionFile.submission_id == submission_id)
                    .order_by(SubmissionFile.original_path.asc())
                ).all()
            )

            # Map previous successful Stage 2 paths so re-runs inspect current Stage 2 filenames
            # (proving idempotency: already-renamed files stay compliant & never double-prefix!)
            prev_final_by_file_id: dict[str, FileRenameOperation] = {}
            if prev_run and prev_run.status in (
                Stage2Status.COMPLETED.value,
                Stage2Status.COMPLETED_WITH_WARNINGS.value,
            ):
                prev_ops = list(
                    db.scalars(
                        select(FileRenameOperation).where(
                            FileRenameOperation.stage2_run_id == prev_run.id
                        )
                    ).all()
                )
                for pop in prev_ops:
                    if pop.included_in_download and pop.final_path:
                        prev_final_by_file_id[pop.file_id] = pop

            # --- Phase 2A: Naming Convention Validation & Automated Renaming ---
            rename_inputs: list[RenameCandidateInput] = []
            for f in files:
                src_rel: str | None = None
                src_abs: Path | None = None
                src_sha: str | None = f.processed_sha256 or f.sha256

                if f.included_in_download:
                    prev_ren = prev_final_by_file_id.get(f.id)
                    if (
                        prev_ren
                        and prev_ren.final_path
                        and prev_ren.iit_code == iit_assignment.iit_code
                        and prev_ren.event_code == event_code
                    ):
                        candidate_stage2 = self.storage.safe_resolve_under(
                            stage2_dir, prev_ren.final_path
                        )
                        if candidate_stage2.is_file():
                            src_rel = prev_ren.final_path
                            src_abs = candidate_stage2
                            src_sha = prev_ren.final_sha256 or src_sha

                    if src_abs is None and f.processed_path:
                        candidate_stage1 = self.storage.safe_resolve_under(
                            stage1_dir, f.processed_path
                        )
                        src_rel = f.processed_path
                        src_abs = candidate_stage1

                rename_inputs.append(
                    RenameCandidateInput(
                        file_id=f.id,
                        original_path=f.original_path,
                        original_filename=f.original_filename,
                        source_relative_path=src_rel,
                        source_absolute_path=src_abs,
                        included_in_download=f.included_in_download,
                        source_sha256=src_sha,
                        exclusion_reason=f.reason if not f.included_in_download else None,
                    )
                )

            batch_rename = self.renamer.process_files(
                competition_id=submission.competition_id,
                candidates=rename_inputs,
                target_dir=stage2_dir,
                existing_temporary_code=iit_assignment.iit_code
                if iit_assignment.is_temporary
                else None,
            )
            rename_records = persist_rename_audit(
                db,
                submission_id=submission.id,
                stage2_run=stage2_run,
                batch_result=batch_rename,
            )

            self._record_event(
                db,
                submission.id,
                "stage2_naming_completed",
                (
                    f"Naming standardization complete: {batch_rename.total_files_inspected} inspected, "
                    f"{batch_rename.already_compliant_files} compliant, {batch_rename.renamed_files} renamed, "
                    f"{batch_rename.collision_count} collision(s), {batch_rename.failed_renames} failed."
                ),
                level=(
                    "warning"
                    if batch_rename.failed_renames > 0 or batch_rename.collision_count > 0
                    else "info"
                ),
                details={
                    "total_files_inspected": batch_rename.total_files_inspected,
                    "already_compliant_files": batch_rename.already_compliant_files,
                    "renamed_files": batch_rename.renamed_files,
                    "failed_renames": batch_rename.failed_renames,
                    "collision_count": batch_rename.collision_count,
                    "skipped_files": batch_rename.skipped_files,
                },
            )
            db.commit()

            # --- Phase 2B: Image Extraction & Deduplication ---
            stage2_run.status = Stage2Status.EXTRACTING_IMAGES.value
            stage2_run.current_operation = (
                "Extracting standalone and embedded images & computing hashes"
            )
            submission.current_operation = "Stage 2: Extracting and deduplicating images"
            db.commit()

            rename_by_file_id = {r.file_id: r for r in rename_records}
            extraction_inputs: list[ExtractionFileInput] = []
            for f in files:
                ren = rename_by_file_id.get(f.id)
                final_rel = ren.final_path if ren else None
                disk_path: Path | None = None
                effective_format = f.processed_format or f.detected_format

                if final_rel:
                    cand_disk = self.storage.safe_resolve_under(stage2_dir, final_rel)
                    if cand_disk.is_file():
                        disk_path = cand_disk
                elif f.processed_path:
                    cand_s1 = self.storage.safe_resolve_under(stage1_dir, f.processed_path)
                    if cand_s1.is_file():
                        disk_path = cand_s1

                extraction_inputs.append(
                    ExtractionFileInput(
                        file_id=f.id,
                        original_path=f.original_path,
                        final_path=final_rel,
                        disk_path=disk_path,
                        detected_format=effective_format,
                        file_category=f.file_category,
                        is_corrupted=(f.detection_status == DetectionStatus.CORRUPTED.value),
                        corrupted_reason=f.reason
                        if f.detection_status == DetectionStatus.CORRUPTED.value
                        else None,
                    )
                )

            extraction_result = self.image_pipeline.extract_for_submission(
                submission_id=submission.id,
                files=extraction_inputs,
            )

            # Persist ExtractedImage rows and resolve duplicate temp_keys -> DB IDs
            temp_key_to_db_id: dict[str, str] = {}
            persisted_images: list[ExtractedImage] = []
            for cand in extraction_result.candidates:
                img_row = ExtractedImage(
                    submission_id=submission.id,
                    stage2_run_id=stage2_run.id,
                    parent_file_id=cand.parent_file_id,
                    parent_original_path=cand.parent_original_path,
                    parent_final_path=cand.parent_final_path,
                    image_location=cand.image_location,
                    extraction_method=cand.extraction_method,
                    is_standalone=cand.is_standalone,
                    assessable=cand.assessable,
                    not_assessable_reason=cand.not_assessable_reason,
                    filtered_out=cand.filtered_out,
                    filter_reason=cand.filter_reason,
                    width=cand.width,
                    height=cand.height,
                    image_format=cand.image_format,
                    mime_type=cand.mime_type,
                    size_bytes=cand.size_bytes,
                    sha256=cand.sha256,
                    perceptual_hash=cand.perceptual_hash,
                    is_exact_duplicate=cand.is_exact_duplicate,
                    near_duplicate_hamming_distance=cand.near_duplicate_hamming_distance,
                    extracted_storage_path=cand.extracted_storage_path,
                    thumbnail_storage_path=cand.thumbnail_storage_path,
                    metadata_json=cand.metadata,
                )
                db.add(img_row)
                db.flush()
                temp_key_to_db_id[cand.temp_key] = img_row.id
                persisted_images.append(img_row)

            # Second pass: link duplicate/near-duplicate DB IDs
            for cand, img_row in zip(extraction_result.candidates, persisted_images):
                if cand.duplicate_of_temp_key:
                    img_row.duplicate_of_image_id = temp_key_to_db_id.get(
                        cand.duplicate_of_temp_key
                    )
                if cand.near_duplicate_of_temp_key:
                    img_row.near_duplicate_of_image_id = temp_key_to_db_id.get(
                        cand.near_duplicate_of_temp_key
                    )

            stage2_run.total_images_discovered = extraction_result.total_images_discovered
            stage2_run.assessable_images = extraction_result.assessable_images
            stage2_run.unique_images_count = extraction_result.unique_images_count
            stage2_run.duplicate_images_count = extraction_result.duplicate_images_count
            stage2_run.near_duplicate_images_count = (
                extraction_result.near_duplicate_images_count
            )
            stage2_run.filtered_out_images_count = extraction_result.filtered_out_images_count
            stage2_run.images_not_assessable = extraction_result.images_not_assessable

            run_meta = dict(stage2_run.metadata_json or {})
            run_meta["filter_criteria"] = extraction_result.filter_criteria
            run_meta["skipped_video_files"] = extraction_result.skipped_video_files
            stage2_run.metadata_json = run_meta

            self._record_event(
                db,
                submission.id,
                "stage2_image_extraction_completed",
                (
                    f"Extracted {extraction_result.total_images_discovered} image item(s): "
                    f"{extraction_result.assessable_images} assessable "
                    f"({extraction_result.unique_images_count} unique, "
                    f"{extraction_result.duplicate_images_count} exact duplicates, "
                    f"{extraction_result.near_duplicate_images_count} near-duplicates), "
                    f"{extraction_result.filtered_out_images_count} filtered out, "
                    f"{extraction_result.images_not_assessable} not assessable."
                ),
                details={
                    "total_images_discovered": extraction_result.total_images_discovered,
                    "assessable_images": extraction_result.assessable_images,
                    "unique_images_count": extraction_result.unique_images_count,
                    "duplicate_images_count": extraction_result.duplicate_images_count,
                    "near_duplicate_images_count": extraction_result.near_duplicate_images_count,
                    "filtered_out_images_count": extraction_result.filtered_out_images_count,
                    "images_not_assessable": extraction_result.images_not_assessable,
                    "skipped_video_files": extraction_result.skipped_video_files,
                },
            )
            db.commit()

            # --- Phase 2C: Reverse Image Source Discovery ---
            stage2_run.status = Stage2Status.SEARCHING_SOURCES.value
            stage2_run.current_operation = (
                "Running reverse-image source discovery and ranking candidates"
            )
            submission.current_operation = "Stage 2: Discovering image sources"
            db.commit()

            discovery_summary = self.source_discovery.run_for_stage2(
                db,
                stage2_run=stage2_run,
                extracted_images=persisted_images,
            )

            self._record_event(
                db,
                submission.id,
                "stage2_source_discovery_completed",
                (
                    f"Reverse-image source discovery finished via '{discovery_summary['provider']}': "
                    f"{discovery_summary['images_analysed']} analysed, "
                    f"{discovery_summary['images_with_high_confidence_match']} high-confidence match(es), "
                    f"{discovery_summary['images_no_reliable_match']} with no reliable match, "
                    f"{discovery_summary['provider_error_count']} provider/config error(s)."
                ),
                level=(
                    "warning"
                    if not discovery_summary["provider_configured"]
                    or discovery_summary["provider_error_count"] > 0
                    else "info"
                ),
                details=discovery_summary,
            )
            db.commit()

            # --- Phase 2D: Manifest Persistence & Completion ---
            stage2_run.status = Stage2Status.PACKAGING.value
            stage2_run.current_operation = "Writing Stage 2 manifest and updating package references"
            db.commit()

            search_jobs = list(
                db.scalars(
                    select(ImageSourceSearchJob).where(
                        ImageSourceSearchJob.stage2_run_id == stage2_run.id
                    )
                ).all()
            )
            jobs_by_image_id = {j.extracted_image_id: j for j in search_jobs}

            all_candidates = list(
                db.scalars(
                    select(ImageSourceCandidate)
                    .where(
                        ImageSourceCandidate.search_job_id.in_([j.id for j in search_jobs])
                    )
                    .order_by(ImageSourceCandidate.rank.asc())
                ).all()
                if search_jobs
                else []
            )
            cands_by_job_id: dict[str, list[ImageSourceCandidate]] = {}
            for c in all_candidates:
                cands_by_job_id.setdefault(c.search_job_id, []).append(c)

            manifest_data = build_stage2_manifest(
                submission=submission,
                files=files,
                stage2_run=stage2_run,
                rename_ops=rename_records,
                extracted_images=persisted_images,
                search_jobs_by_image_id=jobs_by_image_id,
                candidates_by_job_id=cands_by_job_id,
            )
            reports_dir.mkdir(parents=True, exist_ok=True)
            manifest_disk_path = reports_dir / STAGE2_MANIFEST_FILENAME
            manifest_disk_path.write_text(json.dumps(manifest_data, indent=2), encoding="utf-8")
            stage2_run.manifest_path = str(
                manifest_disk_path.relative_to(self.storage.root).as_posix()
            )

            has_stage2_warnings = (
                stage2_run.failed_renames > 0
                or stage2_run.collision_count > 0
                or stage2_run.is_temporary_iit_code
                or stage2_run.provider_error_count > 0
                or stage2_run.images_not_assessable > 0
                or (not stage2_run.provider_configured and stage2_run.assessable_images > 0)
            )

            stage2_run.status = (
                Stage2Status.COMPLETED_WITH_WARNINGS.value
                if has_stage2_warnings
                else Stage2Status.COMPLETED.value
            )
            stage2_run.current_operation = "Stage 2 complete"
            stage2_run.completed_at = _utc_now()

            submission.current_stage = "stage2"
            submission.current_operation = "Stage 2 complete"

            self._record_event(
                db,
                submission.id,
                "stage2_completed",
                (
                    f"Stage 2 finished ({stage2_run.status}): {stage2_run.renamed_files} renamed, "
                    f"{stage2_run.already_compliant_files} compliant, "
                    f"{stage2_run.total_images_discovered} images discovered, "
                    f"{stage2_run.images_with_high_confidence_match} high-confidence source match(es)."
                ),
                level="warning" if has_stage2_warnings else "info",
                details={
                    "stage2_run_id": stage2_run.id,
                    "status": stage2_run.status,
                    "manifest_path": stage2_run.manifest_path,
                },
            )
            db.commit()
            db.refresh(stage2_run)
            return stage2_run

        except Exception as exc:
            logger.exception(
                "Unhandled exception during Stage 2 processing",
                extra={"submission_id": submission_id, "stage2_run_id": stage2_run.id},
            )
            stage2_run.status = Stage2Status.FAILED.value
            stage2_run.current_operation = "Stage 2 failed"
            stage2_run.error_message = (
                f"Stage 2 processing failed unexpectedly: {exc.__class__.__name__}: {exc}"
            )
            stage2_run.completed_at = _utc_now()
            self._record_event(
                db,
                submission.id,
                "stage2_failed",
                stage2_run.error_message,
                level="error",
                details={"stage2_run_id": stage2_run.id},
            )
            db.commit()
            db.refresh(stage2_run)
            return stage2_run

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
                stage="stage2",
                event_type=event_type,
                level=level,
                message=message,
                details_json=details or {},
            )
        )
