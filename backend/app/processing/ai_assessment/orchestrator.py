from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError, as_completed
from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import shutil
from typing import Any
import zipfile

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.storage import StorageManager
from app.models.stage2 import FileRenameOperation, Stage2Run, Stage2Status
from app.models.stage5 import (
    AIAssessmentEvidence,
    AIAssessmentMetric,
    AIAssessmentRun,
    AssessmentStatus,
    ScoreClassification,
    Stage5Run,
    Stage5RunStatus,
)
from app.models.submission import (
    DetectionStatus,
    FileOperation,
    ProcessingEvent,
    Submission,
    SubmissionFile,
)
from app.processing.ai_assessment.image.detectors import ImageAIDetector
from app.processing.ai_assessment.models import (
    AssessmentContext,
    FileAssessmentResult,
    NOT_ASSESSABLE_MESSAGE,
    utc_now,
)
from app.processing.ai_assessment.registry import AssessmentEngineRegistry
from app.processing.ai_assessment.reporting.generator import (
    STAGE5_REPORT_FILENAME,
    build_stage5_report,
)

logger = logging.getLogger(__name__)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class Stage5Processor:
    """
    End-to-end Stage 5 Multimodal AI-Generation Assessment Orchestrator.

    Guarantees:
    - Starts ONLY after Stage 2 has completed successfully (`completed` or `completed_with_warnings`).
    - Assesses files using the final processed Stage 2 file references (never modifying originals!).
    - Runs file-specific engines with bounded concurrency and per-file timeout/failure isolation.
    - Partial failures or unsupported file types NEVER block assessment of remaining files.
    - Records complete audit trail in `file_operations` (stage='stage5') and `processing_events`.
    - Writes a dedicated `stage5_ai_assessment_report.json` without overwriting Stage 1 or Stage 2 manifests.
    - Cleans up all temporary extraction artefacts in `finally`.
    """

    def __init__(
        self,
        *,
        storage: StorageManager,
        settings: Settings | None = None,
        image_detectors: list[ImageAIDetector] | None = None,
    ) -> None:
        self.storage = storage
        self.settings = settings or get_settings()
        self.registry = AssessmentEngineRegistry(
            settings=self.settings,
            image_detectors=image_detectors,
        )

    def _assess_single_file(self, context: AssessmentContext) -> FileAssessmentResult:
        """Dispatch one file to its file-specific engine with full exception safety."""
        started = utc_now()
        engine, resolved_fmt = self.registry.resolve_engine(
            detected_format=context.detected_format,
            original_extension=context.original_extension,
        )

        if context.is_corrupted:
            return FileAssessmentResult(
                file_id=context.file_id,
                filename=context.filename,
                relative_path=context.relative_path,
                file_type=resolved_fmt,
                file_category=context.file_category,
                engine_used=engine.engine_name if engine else "corrupted_file_guard",
                engine_version=engine.engine_version if engine else "1.0.0",
                assessment_status=AssessmentStatus.ASSESSMENT_FAILED,
                evidence_sufficiency=AssessmentStatus.ASSESSMENT_FAILED,
                sufficiency_reason="File is corrupted or unreadable and could not be assessed.",
                summary_message="Assessment failed: corrupted or unreadable file.",
                error_message=context.corrupted_reason or "Corrupted file detected during Stage 1 inspection.",
                limitations=["A failed assessment is NOT a negative AI-generation result."],
                started_at=started,
                completed_at=utc_now(),
            )

        if engine is None:
            return FileAssessmentResult(
                file_id=context.file_id,
                filename=context.filename,
                relative_path=context.relative_path,
                file_type=resolved_fmt,
                file_category=context.file_category,
                engine_used="unassigned",
                engine_version="1.0.0",
                assessment_status=AssessmentStatus.NOT_ASSESSABLE,
                evidence_sufficiency=AssessmentStatus.NOT_ASSESSABLE,
                sufficiency_reason=(
                    f"No reliable file-specific AI assessment engine is currently available "
                    f"for format '{resolved_fmt}'."
                ),
                summary_message=NOT_ASSESSABLE_MESSAGE,
                limitations=[
                    f"Format '{resolved_fmt}' is not currently supported by any Stage 5 assessment engine."
                ],
                started_at=started,
                completed_at=utc_now(),
            )

        # Update context with resolved format label for engine clarity
        context.detected_format = resolved_fmt
        try:
            return engine.assess(context)
        except Exception as exc:
            logger.exception(
                "File assessment engine raised unhandled exception",
                extra={"file_id": context.file_id, "engine": engine.engine_name},
            )
            return FileAssessmentResult(
                file_id=context.file_id,
                filename=context.filename,
                relative_path=context.relative_path,
                file_type=resolved_fmt,
                file_category=context.file_category,
                engine_used=engine.engine_name,
                engine_version=engine.engine_version,
                assessment_status=AssessmentStatus.ASSESSMENT_FAILED,
                evidence_sufficiency=AssessmentStatus.ASSESSMENT_FAILED,
                sufficiency_reason=f"Unhandled error in {engine.engine_name}: {exc.__class__.__name__}",
                summary_message="Assessment failed due to an unexpected processing error.",
                error_message=f"{exc.__class__.__name__}: {exc}",
                limitations=["A failed assessment is NOT a negative AI-generation result."],
                started_at=started,
                completed_at=utc_now(),
            )

    def _resolve_file_disk_reference(
        self,
        *,
        sf: SubmissionFile,
        rename_op: FileRenameOperation | None,
        stage2_dir: Path,
        stage1_dir: Path,
        original_dir: Path,
        stage5_temp_dir: Path,
    ) -> tuple[Path | None, str, str]:
        """
        Resolve final processed submission file path (preferring Stage 2 -> Stage 1 ->
        read-only original file or read-only member extraction from immutable original ZIP).
        Never mutates any original or Stage 1/2 file.
        Returns (disk_path, display_filename, display_relative_path).
        """
        if rename_op and rename_op.final_path:
            cand = self.storage.safe_resolve_under(stage2_dir, rename_op.final_path)
            if cand.is_file():
                return cand, rename_op.final_filename or cand.name, rename_op.final_path

        if sf.processed_path:
            cand = self.storage.safe_resolve_under(stage1_dir, sf.processed_path)
            if cand.is_file():
                return cand, sf.processed_filename or cand.name, sf.processed_path

        # Read-only direct original file fallback (folder/multi-file upload)
        try:
            orig_cand = self.storage.safe_resolve_under(original_dir, sf.original_path)
            if orig_cand.is_file():
                return orig_cand, sf.original_filename, sf.original_path
        except Exception:
            pass

        # Read-only fallback for files excluded in Stage 1 (e.g. UNSPECIFIED) uploaded inside a ZIP
        if sf.detection_status != DetectionStatus.CORRUPTED.value:
            for zip_file in sorted(original_dir.glob("*.zip")):
                try:
                    with zipfile.ZipFile(zip_file, "r") as zf:
                        target_member = None
                        for name in zf.namelist():
                            norm = name.replace("\\", "/").lstrip("./")
                            if norm == sf.original_path or norm.endswith(f"/{sf.original_path}"):
                                target_member = name
                                break
                        if target_member is not None:
                            info = zf.getinfo(target_member)
                            if info.file_size <= self.settings.ai_assessment_max_file_size_bytes:
                                dest = stage5_temp_dir / "ro_orig" / f"{sf.id}_{Path(sf.original_filename).name}"
                                dest.parent.mkdir(parents=True, exist_ok=True)
                                with zf.open(info, "r") as src, dest.open("wb") as out:
                                    shutil.copyfileobj(src, out)
                                return dest, sf.original_filename, sf.original_path
                except Exception:
                    continue

        return None, sf.original_filename, sf.original_path

    def process_submission(
        self,
        db: Session,
        submission_id: str,
        *,
        job_id: str | None = None,
    ) -> Stage5Run:
        submission = db.get(Submission, submission_id)
        if submission is None:
            raise ValueError(f"Submission '{submission_id}' not found in database.")

        latest_stage2 = db.scalars(
            select(Stage2Run)
            .where(Stage2Run.submission_id == submission_id)
            .order_by(Stage2Run.run_number.desc())
            .limit(1)
        ).first()
        if latest_stage2 is None or latest_stage2.status not in (
            Stage2Status.COMPLETED.value,
            Stage2Status.COMPLETED_WITH_WARNINGS.value,
        ):
            st2_status = latest_stage2.status if latest_stage2 else "not_started"
            raise ValueError(
                f"Stage 5 requires Stage 2 to complete first; current Stage 2 status is '{st2_status}'."
            )

        # Sync engine registry table
        self.registry.sync_to_database(db)

        dirs = self.storage.ensure_submission_directories(submission_id)
        stage1_dir = dirs["stage1"]
        stage2_dir = dirs["stage2"]
        original_dir = dirs["original"]
        reports_dir = dirs["reports"]
        stage5_temp_dir = self.storage.submission_stage5_temp_dir(submission_id)
        stage5_temp_dir.mkdir(parents=True, exist_ok=True)

        prev_run = db.scalars(
            select(Stage5Run)
            .where(Stage5Run.submission_id == submission_id)
            .order_by(Stage5Run.run_number.desc())
            .limit(1)
        ).first()
        next_run_number = (prev_run.run_number + 1) if prev_run else 1

        health_info = self.registry.health_summary()
        stage5_run = Stage5Run(
            submission_id=submission.id,
            stage2_run_id=latest_stage2.id,
            run_number=next_run_number,
            status=Stage5RunStatus.ASSESSING.value,
            current_operation="Preparing file-specific AI-generation assessment queue",
            job_id=job_id,
            external_detectors_enabled=bool(self.settings.ai_assessment_external_enabled),
            red_flag_threshold=float(self.settings.ai_assessment_red_flag_threshold),
            detector_summary_json={
                "external_services_enabled": health_info["external_services_enabled"],
                "external_provider": health_info["external_provider"],
                "configured_detectors": health_info["configured_detectors"],
            },
            started_at=_utc_now(),
        )
        db.add(stage5_run)
        db.flush()

        submission.current_stage = "stage5"
        submission.current_operation = "Stage 5: Running multimodal AI-generation assessment"
        self._record_event(
            db,
            submission.id,
            "stage5_started",
            (
                f"Started Stage 5 AI assessment run #{next_run_number} "
                f"(external_detectors_enabled={self.settings.ai_assessment_external_enabled}, "
                f"red_flag_threshold=>{self.settings.ai_assessment_red_flag_threshold:.1f}%)."
            ),
            details={
                "stage5_run_id": stage5_run.id,
                "run_number": next_run_number,
                "stage2_run_id": latest_stage2.id,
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
            rename_ops = list(
                db.scalars(
                    select(FileRenameOperation).where(
                        FileRenameOperation.stage2_run_id == latest_stage2.id
                    )
                ).all()
            )
            rename_by_file_id = {r.file_id: r for r in rename_ops}

            stage5_run.total_files = len(files)
            stage5_run.current_operation = (
                f"Assessing {len(files)} submission file(s) using file-specific engines"
            )
            db.commit()

            # Prepare AssessmentContext per file
            contexts: list[tuple[SubmissionFile, AssessmentContext]] = []
            for sf in files:
                ren = rename_by_file_id.get(sf.id)
                disk_path, disp_name, disp_rel = self._resolve_file_disk_reference(
                    sf=sf,
                    rename_op=ren,
                    stage2_dir=stage2_dir,
                    stage1_dir=stage1_dir,
                    original_dir=original_dir,
                    stage5_temp_dir=stage5_temp_dir,
                )
                effective_fmt = (sf.processed_format or sf.detected_format or "unknown").lower()
                ext = Path(disp_name).suffix.lower() or sf.original_extension.lower()
                size_bytes = disk_path.stat().st_size if (disk_path and disk_path.is_file()) else sf.size_bytes
                ctx = AssessmentContext(
                    submission_id=submission.id,
                    file_id=sf.id,
                    file_path=disk_path or (stage2_dir / "__missing__"),
                    filename=disp_name,
                    relative_path=disp_rel,
                    detected_format=effective_fmt,
                    file_category=sf.file_category,
                    original_extension=ext,
                    size_bytes=size_bytes,
                    temp_dir=stage5_temp_dir,
                    max_file_size_bytes=self.settings.ai_assessment_max_file_size_bytes,
                    per_file_timeout_seconds=self.settings.ai_assessment_per_file_timeout_seconds,
                    is_corrupted=(
                        sf.detection_status == DetectionStatus.CORRUPTED.value
                        or disk_path is None
                    ),
                    corrupted_reason=(
                        sf.reason
                        if sf.detection_status == DetectionStatus.CORRUPTED.value
                        else ("Processed file could not be located on disk." if disk_path is None else None)
                    ),
                )
                contexts.append((sf, ctx))

            # Execute file assessments with bounded concurrency and per-file timeout safety
            results_by_file_id: dict[str, FileAssessmentResult] = {}
            max_workers = max(1, min(self.settings.ai_assessment_max_concurrency, max(1, len(contexts))))
            per_file_timeout = float(self.settings.ai_assessment_per_file_timeout_seconds)

            if max_workers == 1 or len(contexts) <= 1:
                for _sf, ctx in contexts:
                    results_by_file_id[ctx.file_id] = self._assess_single_file(ctx)
            else:
                with ThreadPoolExecutor(max_workers=max_workers) as pool:
                    future_map = {
                        pool.submit(self._assess_single_file, ctx): ctx for _sf, ctx in contexts
                    }
                    for future in as_completed(future_map):
                        ctx = future_map[future]
                        try:
                            results_by_file_id[ctx.file_id] = future.result(timeout=per_file_timeout)
                        except FuturesTimeoutError:
                            results_by_file_id[ctx.file_id] = FileAssessmentResult(
                                file_id=ctx.file_id,
                                filename=ctx.filename,
                                relative_path=ctx.relative_path,
                                file_type=ctx.detected_format,
                                file_category=ctx.file_category,
                                engine_used="timeout_guard",
                                engine_version="1.0.0",
                                assessment_status=AssessmentStatus.ASSESSMENT_FAILED,
                                evidence_sufficiency=AssessmentStatus.ASSESSMENT_FAILED,
                                sufficiency_reason=(
                                    f"Assessment timed out after {int(per_file_timeout)}s."
                                ),
                                summary_message="Assessment failed: per-file timeout exceeded.",
                                error_message=f"Timed out after {int(per_file_timeout)} seconds.",
                                limitations=["A timed-out assessment is NOT a negative AI-generation result."],
                            )
                        except Exception as exc:
                            results_by_file_id[ctx.file_id] = FileAssessmentResult(
                                file_id=ctx.file_id,
                                filename=ctx.filename,
                                relative_path=ctx.relative_path,
                                file_type=ctx.detected_format,
                                file_category=ctx.file_category,
                                engine_used="worker_guard",
                                engine_version="1.0.0",
                                assessment_status=AssessmentStatus.ASSESSMENT_FAILED,
                                evidence_sufficiency=AssessmentStatus.ASSESSMENT_FAILED,
                                sufficiency_reason=f"Worker error: {exc.__class__.__name__}",
                                summary_message="Assessment failed unexpectedly.",
                                error_message=f"{exc.__class__.__name__}: {exc}",
                                limitations=["A failed assessment is NOT a negative AI-generation result."],
                            )

            # Persist per-file runs, metrics, evidence, and append-only audit trail
            persisted_runs: list[AIAssessmentRun] = []
            metrics_by_run_id: dict[str, list[AIAssessmentMetric]] = {}
            evidence_by_run_id: dict[str, list[AIAssessmentEvidence]] = {}

            assessed_cnt = 0
            insuff_cnt = 0
            not_assessable_cnt = 0
            failed_cnt = 0
            red_flag_cnt = 0
            elevated_cnt = 0

            for sf, ctx in contexts:
                res = results_by_file_id[ctx.file_id]

                if res.assessment_status == AssessmentStatus.ASSESSED:
                    assessed_cnt += 1
                elif res.assessment_status == AssessmentStatus.INSUFFICIENT_EVIDENCE:
                    insuff_cnt += 1
                elif res.assessment_status == AssessmentStatus.NOT_ASSESSABLE:
                    not_assessable_cnt += 1
                elif res.assessment_status == AssessmentStatus.ASSESSMENT_FAILED:
                    failed_cnt += 1

                if res.red_flag:
                    red_flag_cnt += 1
                elif res.classification == ScoreClassification.ELEVATED_INDICATION:
                    elevated_cnt += 1

                ar_row = AIAssessmentRun(
                    stage5_run_id=stage5_run.id,
                    submission_id=submission.id,
                    file_id=sf.id,
                    filename=res.filename,
                    relative_path=res.relative_path,
                    file_type=res.file_type,
                    file_category=res.file_category,
                    assessment_status=res.assessment_status.value,
                    engine_used=res.engine_used,
                    engine_version=res.engine_version,
                    started_at=res.started_at,
                    completed_at=res.completed_at,
                    overall_score=res.overall_score,
                    score_type=res.score_type,
                    is_calibrated_probability=res.is_calibrated_probability,
                    classification=res.classification.value if res.classification else None,
                    red_flag=res.red_flag,
                    red_flag_warning=res.red_flag_warning,
                    evidence_sufficiency=res.evidence_sufficiency.value,
                    sufficiency_reason=res.sufficiency_reason,
                    techniques_used_json=res.techniques_used,
                    detector_info_json=[d.to_dict() for d in res.detectors],
                    limitations_json=res.limitations,
                    summary_message=res.summary_message,
                    error_message=res.error_message,
                    metadata_json=res.metadata,
                )
                db.add(ar_row)
                db.flush()
                persisted_runs.append(ar_row)

                m_rows: list[AIAssessmentMetric] = []
                for m in res.metrics:
                    mrow = AIAssessmentMetric(
                        assessment_run_id=ar_row.id,
                        submission_id=submission.id,
                        file_id=sf.id,
                        metric_name=m.metric_name,
                        metric_category=m.metric_category,
                        correlation_group=m.correlation_group,
                        metric_value_num=m.metric_value_num,
                        metric_value_text=m.metric_value_text,
                        metric_unit=m.metric_unit,
                        indicator_score=m.indicator_score,
                        weight=m.weight,
                        metric_interpretation=m.metric_interpretation,
                        evidence_description=m.evidence_description,
                        reliability=m.reliability,
                        limitations=m.limitations,
                        detector_version=m.detector_version,
                        contributes_to_score=m.contributes_to_score,
                        details_json=m.details,
                    )
                    db.add(mrow)
                    m_rows.append(mrow)
                metrics_by_run_id[ar_row.id] = m_rows

                e_rows: list[AIAssessmentEvidence] = []
                for e in res.evidence:
                    erow = AIAssessmentEvidence(
                        assessment_run_id=ar_row.id,
                        submission_id=submission.id,
                        file_id=sf.id,
                        evidence_type=e.evidence_type,
                        evidence_description=e.evidence_description,
                        severity=e.severity,
                        file_location=e.file_location,
                        video_timestamp_seconds=e.video_timestamp_seconds,
                        document_page=e.document_page,
                        supporting_metadata_json=e.supporting_metadata,
                        technical_details_json=e.technical_details,
                    )
                    db.add(erow)
                    e_rows.append(erow)
                evidence_by_run_id[ar_row.id] = e_rows

                # Append-only audit log entry in file_operations (Requirement §22.12)
                db.add(
                    FileOperation(
                        submission_id=submission.id,
                        file_id=sf.id,
                        stage="stage5",
                        operation_type="ai_assessment",
                        original_filename=sf.original_filename,
                        resulting_filename=res.filename,
                        source_format=res.file_type,
                        target_format=res.file_type,
                        source_sha256=sf.processed_sha256 or sf.sha256,
                        resulting_sha256=sf.processed_sha256 or sf.sha256,
                        success=(res.assessment_status != AssessmentStatus.ASSESSMENT_FAILED),
                        explanation=res.summary_message or res.sufficiency_reason,
                        details_json={
                            "stage5_run_id": stage5_run.id,
                            "assessment_run_id": ar_row.id,
                            "engine_used": res.engine_used,
                            "engine_version": res.engine_version,
                            "assessment_status": res.assessment_status.value,
                            "overall_score": res.overall_score,
                            "classification": res.classification.value if res.classification else None,
                            "red_flag": res.red_flag,
                        },
                    )
                )

            stage5_run.processed_files = len(persisted_runs)
            stage5_run.assessed_files = assessed_cnt
            stage5_run.insufficient_evidence_files = insuff_cnt
            stage5_run.not_assessable_files = not_assessable_cnt
            stage5_run.failed_files = failed_cnt
            stage5_run.red_flag_files = red_flag_cnt
            stage5_run.elevated_files = elevated_cnt

            # Generate dedicated Stage 5 Final Assessment Report (NEVER overwrites Stage 1/2 manifests)
            stage5_run.status = Stage5RunStatus.GENERATING_REPORT.value
            stage5_run.current_operation = "Generating Stage 5 comprehensive AI assessment report"
            db.flush()

            report_payload = build_stage5_report(
                submission=submission,
                stage5_run=stage5_run,
                file_runs=persisted_runs,
                metrics_by_run_id=metrics_by_run_id,
                evidence_by_run_id=evidence_by_run_id,
                engine_descriptors=[d.to_dict() for d in self.registry.list_descriptors()],
            )
            reports_dir.mkdir(parents=True, exist_ok=True)
            report_disk_path = reports_dir / STAGE5_REPORT_FILENAME
            report_disk_path.write_text(json.dumps(report_payload, indent=2), encoding="utf-8")
            stage5_run.report_path = str(
                report_disk_path.relative_to(self.storage.root).as_posix()
            )

            has_warnings = (
                red_flag_cnt > 0
                or elevated_cnt > 0
                or failed_cnt > 0
                or not_assessable_cnt > 0
            )
            stage5_run.status = (
                Stage5RunStatus.COMPLETED_WITH_WARNINGS.value
                if has_warnings
                else Stage5RunStatus.COMPLETED.value
            )
            stage5_run.current_operation = "Stage 5 AI assessment complete"
            stage5_run.completed_at = _utc_now()

            submission.current_stage = "stage5"
            submission.current_operation = "Stage 5 AI assessment complete"

            self._record_event(
                db,
                submission.id,
                "stage5_completed",
                (
                    f"Stage 5 AI assessment finished ({stage5_run.status}): "
                    f"{assessed_cnt} assessed, {insuff_cnt} insufficient evidence, "
                    f"{not_assessable_cnt} not assessable, {failed_cnt} failed, "
                    f"{red_flag_cnt} red flag(s)."
                ),
                level="warning" if has_warnings else "info",
                details={
                    "stage5_run_id": stage5_run.id,
                    "assessed_files": assessed_cnt,
                    "insufficient_evidence_files": insuff_cnt,
                    "not_assessable_files": not_assessable_cnt,
                    "failed_files": failed_cnt,
                    "red_flag_files": red_flag_cnt,
                    "report_path": stage5_run.report_path,
                },
            )
            db.commit()
            db.refresh(stage5_run)
            return stage5_run

        except Exception as exc:
            logger.exception(
                "Unhandled exception during Stage 5 AI assessment",
                extra={"submission_id": submission_id, "stage5_run_id": stage5_run.id},
            )
            stage5_run.status = Stage5RunStatus.FAILED.value
            stage5_run.current_operation = "Stage 5 AI assessment failed"
            stage5_run.error_message = (
                f"Stage 5 assessment failed unexpectedly: {exc.__class__.__name__}: {exc}"
            )
            stage5_run.completed_at = _utc_now()
            self._record_event(
                db,
                submission.id,
                "stage5_failed",
                stage5_run.error_message,
                level="error",
                details={"stage5_run_id": stage5_run.id},
            )
            db.commit()
            db.refresh(stage5_run)
            return stage5_run
        finally:
            # Always clean up temporary extraction artefacts
            shutil.rmtree(stage5_temp_dir, ignore_errors=True)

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
                stage="stage5",
                event_type=event_type,
                level=level,
                message=message,
                details_json=details or {},
            )
        )
