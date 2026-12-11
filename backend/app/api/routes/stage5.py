from datetime import datetime, timezone
import json
import logging

from fastapi import APIRouter, Depends, Query, status
from fastapi.responses import FileResponse, JSONResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.exceptions import (
    Stage5NotFoundError,
    Stage5NotReadyError,
    Stage5ReportNotFoundError,
    SubmissionFileNotFoundError,
    SubmissionNotFoundError,
    SubmissionValidationError,
)
from app.core.storage import StorageManager, get_storage_manager
from app.database.session import get_db
from app.models.stage2 import Stage2Run, Stage2Status
from app.models.stage5 import (
    AIAssessmentEvidence,
    AIAssessmentMetric,
    AIAssessmentRun,
    Stage5Run,
    Stage5RunStatus,
)
from app.models.submission import FileOperation, ProcessingEvent, Submission
from app.processing.ai_assessment.models import (
    HUMAN_REVIEW_DISCLAIMER,
    RED_FLAG_WARNING,
)
from app.processing.ai_assessment.registry import AssessmentEngineRegistry
from app.processing.ai_assessment.reporting.generator import STAGE5_REPORT_FILENAME
from app.schemas.stage5 import (
    AIAssessmentEnginesResponse,
    AIAssessmentEvidenceSchema,
    AIAssessmentFileSummarySchema,
    AIAssessmentHealthResponse,
    AIAssessmentMetricSchema,
    Stage5CountsSchema,
    Stage5EngineDescriptorSchema,
    Stage5FileDetailResponse,
    Stage5FilesListResponse,
    Stage5ProgressResponse,
    Stage5RunSchema,
    Stage5SummaryResponse,
    Stage5TriggerResponse,
)
from app.schemas.submission import FileOperationSchema, ProcessingEventSchema
from app.workers.tasks import enqueue_stage5_submission_job

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Stage 5 AI Assessment"])


def _get_submission_or_404(db: Session, submission_id: str) -> Submission:
    submission = db.get(Submission, submission_id)
    if submission is None:
        raise SubmissionNotFoundError(submission_id)
    return submission


def _get_latest_stage2_run(db: Session, submission_id: str) -> Stage2Run | None:
    return db.scalars(
        select(Stage2Run)
        .where(Stage2Run.submission_id == submission_id)
        .order_by(Stage2Run.run_number.desc())
        .limit(1)
    ).first()


def _get_latest_stage5_run(db: Session, submission_id: str) -> Stage5Run | None:
    return db.scalars(
        select(Stage5Run)
        .where(Stage5Run.submission_id == submission_id)
        .order_by(Stage5Run.run_number.desc())
        .limit(1)
    ).first()


def _get_latest_stage5_run_or_404(db: Session, submission_id: str) -> Stage5Run:
    run = _get_latest_stage5_run(db, submission_id)
    if run is None:
        raise Stage5NotFoundError(submission_id)
    return run


def _to_run_schema(run: Stage5Run) -> Stage5RunSchema:
    return Stage5RunSchema(
        id=run.id,
        submission_id=run.submission_id,
        stage2_run_id=run.stage2_run_id,
        run_number=run.run_number,
        status=run.status,
        current_operation=run.current_operation,
        job_id=run.job_id,
        total_files=run.total_files,
        processed_files=run.processed_files,
        assessed_files=run.assessed_files,
        insufficient_evidence_files=run.insufficient_evidence_files,
        not_assessable_files=run.not_assessable_files,
        failed_files=run.failed_files,
        red_flag_files=run.red_flag_files,
        elevated_files=run.elevated_files,
        external_detectors_enabled=run.external_detectors_enabled,
        red_flag_threshold=run.red_flag_threshold,
        detector_summary=run.detector_summary_json or {},
        report_available=bool(run.report_path),
        error_message=run.error_message,
        started_at=run.started_at,
        completed_at=run.completed_at,
        created_at=run.created_at,
        updated_at=run.updated_at,
    )


def _to_file_summary_schema(
    row: AIAssessmentRun,
    *,
    metrics_count: int = 0,
    evidence_count: int = 0,
) -> AIAssessmentFileSummarySchema:
    return AIAssessmentFileSummarySchema(
        id=row.id,
        stage5_run_id=row.stage5_run_id,
        submission_id=row.submission_id,
        file_id=row.file_id,
        filename=row.filename,
        relative_path=row.relative_path,
        file_type=row.file_type,
        file_category=row.file_category,
        assessment_status=row.assessment_status,
        engine_used=row.engine_used,
        engine_version=row.engine_version,
        overall_score=row.overall_score,
        score_type=row.score_type,
        is_calibrated_probability=row.is_calibrated_probability,
        classification=row.classification,
        red_flag=row.red_flag,
        red_flag_warning=row.red_flag_warning,
        evidence_sufficiency=row.evidence_sufficiency,
        sufficiency_reason=row.sufficiency_reason,
        techniques_used=list(row.techniques_used_json or []),
        detector_info=list(row.detector_info_json or []),
        limitations=list(row.limitations_json or []),
        summary_message=row.summary_message,
        error_message=row.error_message,
        metrics_count=metrics_count,
        evidence_count=evidence_count,
        started_at=row.started_at,
        completed_at=row.completed_at,
    )


def _compute_stage5_progress(
    stage2_run: Stage2Run | None,
    stage5_run: Stage5Run | None,
) -> tuple[str, float, dict[str, str]]:
    steps = {
        "dispatch": "pending",
        "file_assessment": "pending",
        "scoring": "pending",
        "reporting": "pending",
    }

    if stage5_run is None:
        if stage2_run is None:
            return Stage5RunStatus.PENDING.value, 0.0, steps
        if stage2_run.status == Stage2Status.FAILED.value:
            return "skipped", 0.0, steps
        if stage2_run.status in (
            Stage2Status.COMPLETED.value,
            Stage2Status.COMPLETED_WITH_WARNINGS.value,
        ):
            return Stage5RunStatus.QUEUED.value, 5.0, steps
        return Stage5RunStatus.PENDING.value, 0.0, steps

    st = stage5_run.status
    if st == Stage5RunStatus.QUEUED.value:
        return st, 5.0, steps
    if st == Stage5RunStatus.ASSESSING.value:
        steps["dispatch"] = "completed"
        steps["file_assessment"] = "in_progress"
        total = max(stage5_run.total_files, 1)
        frac = min(stage5_run.processed_files / total, 1.0)
        return st, round(20.0 + frac * 60.0, 1), steps
    if st == Stage5RunStatus.GENERATING_REPORT.value:
        steps["dispatch"] = "completed"
        steps["file_assessment"] = "completed"
        steps["scoring"] = "completed"
        steps["reporting"] = "in_progress"
        return st, 90.0, steps
    if st in (
        Stage5RunStatus.COMPLETED.value,
        Stage5RunStatus.COMPLETED_WITH_WARNINGS.value,
    ):
        for k in steps:
            steps[k] = "completed"
        return st, 100.0, steps
    if st == Stage5RunStatus.FAILED.value:
        steps["dispatch"] = "completed"
        steps["file_assessment"] = "failed"
        return st, 100.0, steps

    return st, 0.0, steps


@router.get(
    "/ai-assessment/engines",
    response_model=AIAssessmentEnginesResponse,
    summary="List registered Stage 5 AI assessment engines, supported formats, and limitations",
)
def list_ai_assessment_engines() -> AIAssessmentEnginesResponse:
    settings = get_settings()
    registry = AssessmentEngineRegistry(settings=settings)
    descriptors = [
        Stage5EngineDescriptorSchema(**d.to_dict()) for d in registry.list_descriptors()
    ]
    return AIAssessmentEnginesResponse(
        engines=descriptors,
        external_services_enabled=bool(settings.ai_assessment_external_enabled),
        red_flag_threshold=float(settings.ai_assessment_red_flag_threshold),
        human_review_disclaimer=HUMAN_REVIEW_DISCLAIMER,
    )


@router.get(
    "/ai-assessment/health",
    response_model=AIAssessmentHealthResponse,
    summary="Inspect Stage 5 AI assessment engine readiness and privacy/detector configuration",
)
def get_ai_assessment_health() -> AIAssessmentHealthResponse:
    settings = get_settings()
    registry = AssessmentEngineRegistry(settings=settings)
    summary = registry.health_summary()
    return AIAssessmentHealthResponse(
        status=summary["status"],
        ai_assessment_enabled=summary["ai_assessment_enabled"],
        auto_chain_after_stage2=summary["auto_chain_after_stage2"],
        red_flag_threshold=summary["red_flag_threshold"],
        external_services_enabled=summary["external_services_enabled"],
        external_provider=summary["external_provider"],
        max_file_size_mb=summary["max_file_size_mb"],
        per_file_timeout_seconds=summary["per_file_timeout_seconds"],
        max_concurrency=summary["max_concurrency"],
        engines_available=summary["engines_available"],
        engines_total=summary["engines_total"],
        configured_detectors=summary["configured_detectors"],
        engines=[Stage5EngineDescriptorSchema(**e) for e in summary["engines"]],
    )


@router.post(
    "/submissions/{submission_id}/stage5/run",
    response_model=Stage5TriggerResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Enqueue Stage 5 multimodal AI assessment or request an idempotent rerun",
)
def trigger_stage5_run(
    submission_id: str,
    db: Session = Depends(get_db),
) -> Stage5TriggerResponse:
    submission = _get_submission_or_404(db, submission_id)
    stage2_run = _get_latest_stage2_run(db, submission_id)
    if stage2_run is None or stage2_run.status not in (
        Stage2Status.COMPLETED.value,
        Stage2Status.COMPLETED_WITH_WARNINGS.value,
    ):
        raise Stage5NotReadyError(
            submission.id,
            stage2_run.status if stage2_run else "not_started",
        )

    try:
        job_id = enqueue_stage5_submission_job(submission.id)
    except Exception as exc:
        logger.exception(
            "Failed to enqueue Stage 5 job",
            extra={"submission_id": submission.id},
        )
        raise SubmissionValidationError(
            "Background processing queue is unavailable for Stage 5.",
            status_code=503,
            error_code="queue_unavailable",
            details={"submission_id": submission.id},
        ) from exc

    db.add(
        ProcessingEvent(
            submission_id=submission.id,
            stage="stage5",
            event_type="stage5_job_enqueued",
            level="info",
            message=f"Queued Stage 5 AI assessment RQ job '{job_id}'.",
            details_json={"job_id": job_id, "stage2_run_id": stage2_run.id},
        )
    )
    db.commit()

    return Stage5TriggerResponse(
        submission_id=submission.id,
        job_id=job_id,
        status=Stage5RunStatus.QUEUED.value,
        message="Stage 5 multimodal AI-generation assessment job queued.",
    )


@router.get(
    "/submissions/{submission_id}/stage5",
    response_model=Stage5SummaryResponse,
    summary="Retrieve overall Stage 5 AI-generation assessment summary",
)
def get_stage5_summary(
    submission_id: str,
    db: Session = Depends(get_db),
) -> Stage5SummaryResponse:
    submission = _get_submission_or_404(db, submission_id)
    settings = get_settings()
    stage2_run = _get_latest_stage2_run(db, submission_id)
    stage5_run = _get_latest_stage5_run(db, submission_id)
    st, _, _ = _compute_stage5_progress(stage2_run, stage5_run)

    events = list(
        db.scalars(
            select(ProcessingEvent)
            .where(
                ProcessingEvent.submission_id == submission_id,
                ProcessingEvent.stage == "stage5",
            )
            .order_by(ProcessingEvent.created_at.asc())
        ).all()
    )

    if stage5_run is None:
        return Stage5SummaryResponse(
            submission_id=submission.id,
            competition_id=submission.competition_id,
            stage5_status=st,
            run=None,
            counts=Stage5CountsSchema(
                total_files=0,
                processed_files=0,
                assessed_files=0,
                insufficient_evidence_files=0,
                not_assessable_files=0,
                failed_files=0,
                red_flag_files=0,
                elevated_files=0,
            ),
            red_flag_threshold=float(settings.ai_assessment_red_flag_threshold),
            red_flag_warning_text=RED_FLAG_WARNING,
            human_review_disclaimer=HUMAN_REVIEW_DISCLAIMER,
            report_ready=False,
            report_download_url=None,
            events=[ProcessingEventSchema.model_validate(e) for e in events],
        )

    report_ready = bool(
        stage5_run.report_path
        and stage5_run.status
        in (
            Stage5RunStatus.COMPLETED.value,
            Stage5RunStatus.COMPLETED_WITH_WARNINGS.value,
        )
    )
    download_url = (
        f"{settings.api_v1_prefix}/submissions/{submission.id}/stage5/report?download=true"
        if report_ready
        else None
    )

    return Stage5SummaryResponse(
        submission_id=submission.id,
        competition_id=submission.competition_id,
        stage5_status=st,
        run=_to_run_schema(stage5_run),
        counts=Stage5CountsSchema(
            total_files=stage5_run.total_files,
            processed_files=stage5_run.processed_files,
            assessed_files=stage5_run.assessed_files,
            insufficient_evidence_files=stage5_run.insufficient_evidence_files,
            not_assessable_files=stage5_run.not_assessable_files,
            failed_files=stage5_run.failed_files,
            red_flag_files=stage5_run.red_flag_files,
            elevated_files=stage5_run.elevated_files,
        ),
        red_flag_threshold=stage5_run.red_flag_threshold,
        red_flag_warning_text=RED_FLAG_WARNING,
        human_review_disclaimer=HUMAN_REVIEW_DISCLAIMER,
        report_ready=report_ready,
        report_download_url=download_url,
        events=[ProcessingEventSchema.model_validate(e) for e in events],
    )


@router.get(
    "/submissions/{submission_id}/stage5/progress",
    response_model=Stage5ProgressResponse,
    summary="Retrieve live Stage 5 AI assessment progress",
)
def get_stage5_progress(
    submission_id: str,
    db: Session = Depends(get_db),
) -> Stage5ProgressResponse:
    submission = _get_submission_or_404(db, submission_id)
    stage2_run = _get_latest_stage2_run(db, submission_id)
    stage5_run = _get_latest_stage5_run(db, submission_id)
    st, pct, steps = _compute_stage5_progress(stage2_run, stage5_run)

    return Stage5ProgressResponse(
        submission_id=submission.id,
        stage5_run_id=stage5_run.id if stage5_run else None,
        status=st,
        current_operation=(
            stage5_run.current_operation
            if stage5_run
            else (
                "Queued for Stage 5 AI assessment worker"
                if st == Stage5RunStatus.QUEUED.value
                else "Waiting for Stage 2 to complete"
            )
        ),
        percentage_completion=pct,
        steps=steps,
        total_files=stage5_run.total_files if stage5_run else 0,
        processed_files=stage5_run.processed_files if stage5_run else 0,
        assessed_files=stage5_run.assessed_files if stage5_run else 0,
        insufficient_evidence_files=stage5_run.insufficient_evidence_files if stage5_run else 0,
        not_assessable_files=stage5_run.not_assessable_files if stage5_run else 0,
        failed_files=stage5_run.failed_files if stage5_run else 0,
        red_flag_files=stage5_run.red_flag_files if stage5_run else 0,
        error_message=stage5_run.error_message if stage5_run else None,
        updated_at=(
            stage5_run.updated_at
            if stage5_run
            else (submission.updated_at or datetime.now(timezone.utc))
        ),
    )


@router.get(
    "/submissions/{submission_id}/stage5/files",
    response_model=Stage5FilesListResponse,
    summary="List paginated per-file Stage 5 AI assessment results",
)
def list_stage5_files(
    submission_id: str,
    assessment_status: str | None = Query(default=None, alias="status"),
    red_flag_only: bool = Query(default=False),
    file_type: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
) -> Stage5FilesListResponse:
    _get_submission_or_404(db, submission_id)
    run = _get_latest_stage5_run_or_404(db, submission_id)

    stmt = select(AIAssessmentRun).where(
        AIAssessmentRun.submission_id == submission_id,
        AIAssessmentRun.stage5_run_id == run.id,
    )
    if assessment_status:
        stmt = stmt.where(AIAssessmentRun.assessment_status == assessment_status)
    if red_flag_only:
        stmt = stmt.where(AIAssessmentRun.red_flag.is_(True))
    if file_type:
        stmt = stmt.where(AIAssessmentRun.file_type == file_type.lower())

    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = list(
        db.scalars(
            stmt.order_by(
                AIAssessmentRun.red_flag.desc(),
                AIAssessmentRun.filename.asc(),
            )
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).all()
    )

    run_ids = [r.id for r in rows]
    metrics_counts: dict[str, int] = {}
    evidence_counts: dict[str, int] = {}
    if run_ids:
        for ar_id, cnt in db.execute(
            select(AIAssessmentMetric.assessment_run_id, func.count(AIAssessmentMetric.id))
            .where(AIAssessmentMetric.assessment_run_id.in_(run_ids))
            .group_by(AIAssessmentMetric.assessment_run_id)
        ).all():
            metrics_counts[str(ar_id)] = int(cnt)
        for ar_id, cnt in db.execute(
            select(AIAssessmentEvidence.assessment_run_id, func.count(AIAssessmentEvidence.id))
            .where(AIAssessmentEvidence.assessment_run_id.in_(run_ids))
            .group_by(AIAssessmentEvidence.assessment_run_id)
        ).all():
            evidence_counts[str(ar_id)] = int(cnt)

    items = [
        _to_file_summary_schema(
            row,
            metrics_count=metrics_counts.get(row.id, 0),
            evidence_count=evidence_counts.get(row.id, 0),
        )
        for row in rows
    ]

    return Stage5FilesListResponse(
        submission_id=submission_id,
        stage5_run_id=run.id,
        total=int(total),
        page=page,
        page_size=page_size,
        red_flag_threshold=run.red_flag_threshold,
        items=items,
    )


@router.get(
    "/submissions/{submission_id}/stage5/files/{file_id}",
    response_model=Stage5FileDetailResponse,
    summary="Retrieve detailed per-file AI assessment metrics, evidence, limitations, and audit trail",
)
def get_stage5_file_detail(
    submission_id: str,
    file_id: str,
    db: Session = Depends(get_db),
) -> Stage5FileDetailResponse:
    _get_submission_or_404(db, submission_id)
    run = _get_latest_stage5_run_or_404(db, submission_id)

    row = db.scalars(
        select(AIAssessmentRun).where(
            AIAssessmentRun.submission_id == submission_id,
            AIAssessmentRun.stage5_run_id == run.id,
            AIAssessmentRun.file_id == file_id,
        )
    ).first()
    if row is None:
        raise SubmissionFileNotFoundError(submission_id, file_id)

    metrics = list(
        db.scalars(
            select(AIAssessmentMetric)
            .where(AIAssessmentMetric.assessment_run_id == row.id)
            .order_by(AIAssessmentMetric.contributes_to_score.desc(), AIAssessmentMetric.created_at.asc())
        ).all()
    )
    evidence = list(
        db.scalars(
            select(AIAssessmentEvidence)
            .where(AIAssessmentEvidence.assessment_run_id == row.id)
            .order_by(AIAssessmentEvidence.created_at.asc())
        ).all()
    )
    ops = list(
        db.scalars(
            select(FileOperation)
            .where(
                FileOperation.submission_id == submission_id,
                FileOperation.file_id == file_id,
                FileOperation.stage == "stage5",
            )
            .order_by(FileOperation.created_at.asc())
        ).all()
    )

    return Stage5FileDetailResponse(
        submission_id=submission_id,
        file_assessment=_to_file_summary_schema(
            row,
            metrics_count=len(metrics),
            evidence_count=len(evidence),
        ),
        metrics=[AIAssessmentMetricSchema.model_validate(m) for m in metrics],
        evidence=[AIAssessmentEvidenceSchema.model_validate(e) for e in evidence],
        metadata=row.metadata_json or {},
        stage5_operations=[FileOperationSchema.model_validate(op) for op in ops],
    )


@router.get(
    "/submissions/{submission_id}/stage5/report",
    summary="Retrieve or download the Stage 5 comprehensive AI assessment report",
)
def get_stage5_report(
    submission_id: str,
    download: bool = Query(default=False),
    db: Session = Depends(get_db),
    storage: StorageManager = Depends(get_storage_manager),
):
    _get_submission_or_404(db, submission_id)
    run = _get_latest_stage5_run_or_404(db, submission_id)
    if not run.report_path:
        raise Stage5ReportNotFoundError(submission_id)

    disk_path = storage.safe_resolve_under(storage.root, run.report_path)
    if not disk_path.is_file():
        raise Stage5ReportNotFoundError(submission_id)

    if download:
        return FileResponse(
            path=str(disk_path),
            media_type="application/json",
            filename=f"{submission_id}_{STAGE5_REPORT_FILENAME}",
        )

    payload = json.loads(disk_path.read_text(encoding="utf-8"))
    return JSONResponse(content=payload)
