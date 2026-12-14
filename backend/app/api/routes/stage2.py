from datetime import datetime, timezone
import logging

from fastapi import APIRouter, Depends, Query, status
from fastapi.responses import FileResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.exceptions import (
    ExtractedImageNotFoundError,
    Stage2NotFoundError,
    Stage2NotReadyError,
    SubmissionFileNotFoundError,
    SubmissionNotFoundError,
    SubmissionValidationError,
)
from app.core.storage import StorageManager, get_storage_manager
from app.database.session import get_db
from app.models.stage2 import (
    ExtractedImage,
    FileRenameOperation,
    ImageSourceCandidate,
    ImageSourceSearchJob,
    Stage2Run,
    Stage2Status,
)
from app.models.submission import (
    FileOperation,
    ProcessingEvent,
    Submission,
    SubmissionStatus,
)
from app.processing.image_source_discovery.registry import get_reverse_image_search_provider
from app.processing.naming_convention.config import NamingConventionConfig
from app.schemas.stage2 import (
    ExtractedImageWithDiscoverySchema,
    FileRenameOperationSchema,
    ImageSourceCandidateSchema,
    ImageSourceSearchJobSchema,
    Stage2ImageDetailResponse,
    Stage2ImageDiscoveryCounts,
    Stage2ImagesListResponse,
    Stage2NamingCounts,
    Stage2NamingFileDetailResponse,
    Stage2NamingListResponse,
    Stage2ProgressResponse,
    Stage2RunSchema,
    Stage2SummaryResponse,
    Stage2TriggerResponse,
)
from app.schemas.submission import FileOperationSchema, ProcessingEventSchema
from app.workers.tasks import enqueue_stage2_submission_job

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Stage 2"])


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


def _get_latest_stage2_run_or_404(db: Session, submission_id: str) -> Stage2Run:
    run = _get_latest_stage2_run(db, submission_id)
    if run is None:
        raise Stage2NotFoundError(submission_id)
    return run


def _compute_stage2_progress(
    submission: Submission,
    run: Stage2Run | None,
) -> tuple[str, float, dict[str, str]]:
    steps = {
        "naming": "pending",
        "image_extraction": "pending",
        "source_discovery": "pending",
        "packaging": "pending",
    }

    if run is None:
        if submission.status == SubmissionStatus.FAILED.value:
            return "skipped", 0.0, steps
        if submission.status in (
            SubmissionStatus.COMPLETED.value,
            SubmissionStatus.COMPLETED_WITH_WARNINGS.value,
        ):
            return Stage2Status.QUEUED.value, 5.0, steps
        return Stage2Status.PENDING.value, 0.0, steps

    st = run.status
    if st == Stage2Status.QUEUED.value:
        return st, 5.0, steps
    if st == Stage2Status.RENAMING.value:
        steps["naming"] = "in_progress"
        return st, 25.0, steps
    if st == Stage2Status.EXTRACTING_IMAGES.value:
        steps["naming"] = "completed"
        steps["image_extraction"] = "in_progress"
        return st, 50.0, steps
    if st == Stage2Status.SEARCHING_SOURCES.value:
        steps["naming"] = "completed"
        steps["image_extraction"] = "completed"
        steps["source_discovery"] = "in_progress"
        return st, 75.0, steps
    if st == Stage2Status.PACKAGING.value:
        steps["naming"] = "completed"
        steps["image_extraction"] = "completed"
        steps["source_discovery"] = "completed"
        steps["packaging"] = "in_progress"
        return st, 92.0, steps
    if st in (
        Stage2Status.COMPLETED.value,
        Stage2Status.COMPLETED_WITH_WARNINGS.value,
    ):
        for k in steps:
            steps[k] = "completed"
        return st, 100.0, steps
    if st == Stage2Status.FAILED.value:
        steps["naming"] = "completed" if run.total_files_inspected > 0 else "failed"
        if run.total_files_inspected > 0:
            steps["image_extraction"] = (
                "completed" if run.total_images_discovered > 0 else "failed"
            )
        return st, 100.0, steps

    return st, 0.0, steps


def _build_extracted_image_payload(
    image: ExtractedImage,
    search_job: ImageSourceSearchJob | None,
    candidates: list[ImageSourceCandidate],
    api_v1_prefix: str,
) -> ExtractedImageWithDiscoverySchema:
    thumb_url = (
        f"{api_v1_prefix}/submissions/{image.submission_id}/stage2/images/{image.id}/thumbnail"
        if image.thumbnail_storage_path
        else None
    )
    primary = [
        ImageSourceCandidateSchema.model_validate(c)
        for c in candidates
        if c.is_primary_result
    ]
    return ExtractedImageWithDiscoverySchema(
        id=image.id,
        submission_id=image.submission_id,
        stage2_run_id=image.stage2_run_id,
        parent_file_id=image.parent_file_id,
        parent_original_path=image.parent_original_path,
        parent_final_path=image.parent_final_path,
        image_location=image.image_location,
        extraction_method=image.extraction_method,
        is_standalone=image.is_standalone,
        assessable=image.assessable,
        not_assessable_reason=image.not_assessable_reason,
        filtered_out=image.filtered_out,
        filter_reason=image.filter_reason,
        width=image.width,
        height=image.height,
        image_format=image.image_format,
        mime_type=image.mime_type,
        size_bytes=image.size_bytes,
        sha256=image.sha256,
        perceptual_hash=image.perceptual_hash,
        is_exact_duplicate=image.is_exact_duplicate,
        duplicate_of_image_id=image.duplicate_of_image_id,
        near_duplicate_of_image_id=image.near_duplicate_of_image_id,
        near_duplicate_hamming_distance=image.near_duplicate_hamming_distance,
        thumbnail_url=thumb_url,
        metadata_json=image.metadata_json or {},
        created_at=image.created_at,
        search_job=ImageSourceSearchJobSchema.model_validate(search_job)
        if search_job
        else None,
        primary_matches=primary,
    )


@router.get(
    "/naming/config",
    summary="Inspect public Stage 2 naming convention & provider readiness",
)
def get_naming_and_stage2_config() -> dict:
    """
    Returns centrally configured competition event codes, confirmed vs temporary
    IIT code configuration, image extraction filter criteria, and reverse-image-search
    provider readiness (never exposing API keys).
    """
    settings = get_settings()
    naming = NamingConventionConfig(settings)
    provider = get_reverse_image_search_provider(settings)
    configured, provider_msg = provider.is_configured()
    is_copyseeker = provider.provider_name == "copyseeker"
    confidence_scoring_applicable = not is_copyseeker
    reverse_image_search_config: dict[str, object] = {
        "provider": provider.provider_name,
        "configured": configured,
        "status_message": provider_msg,
        "confidence_scoring_applicable": confidence_scoring_applicable,
        "high_confidence_threshold": (
            None
            if not confidence_scoring_applicable
            else settings.reverse_image_search_high_confidence_threshold
        ),
        "max_primary_matches": settings.reverse_image_search_max_primary_matches,
    }
    if is_copyseeker:
        reverse_image_search_config["confidence_scoring_note"] = (
            "Confidence scoring and threshold gating are not applicable to Copyseeker; "
            "valid matches are preserved in original provider order."
        )
    return {
        "naming_convention": naming.public_summary(),
        "image_extraction_filters": {
            "min_width": settings.image_extraction_min_width,
            "min_height": settings.image_extraction_min_height,
            "min_area": settings.image_extraction_min_area,
            "max_aspect_ratio": settings.image_extraction_max_aspect_ratio,
            "max_per_file": settings.image_extraction_max_per_file,
            "extract_video_frames": settings.image_extraction_extract_video_frames,
            "near_duplicate_hamming_threshold": settings.image_near_duplicate_hamming_threshold,
        },
        "reverse_image_search": reverse_image_search_config,
    }


@router.post(
    "/submissions/{submission_id}/stage2/run",
    response_model=Stage2TriggerResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Trigger or re-run Stage 2 processing asynchronously via RQ",
)
def trigger_stage2_run(
    submission_id: str,
    db: Session = Depends(get_db),
) -> Stage2TriggerResponse:
    submission = _get_submission_or_404(db, submission_id)
    if submission.status not in (
        SubmissionStatus.COMPLETED.value,
        SubmissionStatus.COMPLETED_WITH_WARNINGS.value,
    ):
        raise Stage2NotReadyError(submission.id, submission.status)

    try:
        job_id = enqueue_stage2_submission_job(submission.id)
    except Exception as exc:
        logger.exception(
            "Failed to enqueue Stage 2 job",
            extra={"submission_id": submission.id},
        )
        raise SubmissionValidationError(
            "Background processing queue is unavailable for Stage 2.",
            status_code=503,
            error_code="queue_unavailable",
            details={"submission_id": submission.id},
        ) from exc

    db.add(
        ProcessingEvent(
            submission_id=submission.id,
            stage="stage2",
            event_type="stage2_job_enqueued",
            level="info",
            message=f"Queued Stage 2 RQ job '{job_id}'.",
            details_json={"job_id": job_id},
        )
    )
    db.commit()

    return Stage2TriggerResponse(
        submission_id=submission.id,
        job_id=job_id,
        status=Stage2Status.QUEUED.value,
        message="Stage 2 naming validation & image source discovery job queued.",
    )


@router.get(
    "/submissions/{submission_id}/stage2",
    response_model=Stage2SummaryResponse,
    summary="Retrieve complete Stage 2 summary (naming + image source discovery)",
)
def get_stage2_summary(
    submission_id: str,
    db: Session = Depends(get_db),
) -> Stage2SummaryResponse:
    submission = _get_submission_or_404(db, submission_id)
    run = _get_latest_stage2_run(db, submission_id)
    stage2_status, _, _ = _compute_stage2_progress(submission, run)

    events = list(
        db.scalars(
            select(ProcessingEvent)
            .where(
                ProcessingEvent.submission_id == submission_id,
                ProcessingEvent.stage == "stage2",
            )
            .order_by(ProcessingEvent.created_at.asc())
        ).all()
    )

    if run is None:
        return Stage2SummaryResponse(
            submission_id=submission.id,
            competition_id=submission.competition_id,
            stage2_status=stage2_status,
            run=None,
            naming_counts=Stage2NamingCounts(
                total_files_inspected=0,
                already_compliant_files=0,
                renamed_files=0,
                failed_renames=0,
                collision_count=0,
                skipped_files=0,
            ),
            image_counts=Stage2ImageDiscoveryCounts(
                total_images_discovered=0,
                assessable_images=0,
                unique_images_count=0,
                duplicate_images_count=0,
                near_duplicate_images_count=0,
                filtered_out_images_count=0,
                images_not_assessable=0,
                images_analysed=0,
                images_with_high_confidence_match=0,
                images_no_reliable_match=0,
                provider_error_count=0,
            ),
            download_ready=False,
            events=[ProcessingEventSchema.model_validate(e) for e in events],
        )

    download_ready = run.status in (
        Stage2Status.COMPLETED.value,
        Stage2Status.COMPLETED_WITH_WARNINGS.value,
    )

    return Stage2SummaryResponse(
        submission_id=submission.id,
        competition_id=submission.competition_id,
        stage2_status=stage2_status,
        run=Stage2RunSchema.model_validate(run),
        naming_counts=Stage2NamingCounts(
            total_files_inspected=run.total_files_inspected,
            already_compliant_files=run.already_compliant_files,
            renamed_files=run.renamed_files,
            failed_renames=run.failed_renames,
            collision_count=run.collision_count,
            skipped_files=run.skipped_files,
        ),
        image_counts=Stage2ImageDiscoveryCounts(
            total_images_discovered=run.total_images_discovered,
            assessable_images=run.assessable_images,
            unique_images_count=run.unique_images_count,
            duplicate_images_count=run.duplicate_images_count,
            near_duplicate_images_count=run.near_duplicate_images_count,
            filtered_out_images_count=run.filtered_out_images_count,
            images_not_assessable=run.images_not_assessable,
            images_analysed=run.images_analysed,
            images_with_high_confidence_match=run.images_with_high_confidence_match,
            images_no_reliable_match=run.images_no_reliable_match,
            provider_error_count=run.provider_error_count,
        ),
        download_ready=download_ready,
        events=[ProcessingEventSchema.model_validate(e) for e in events],
    )


@router.get(
    "/submissions/{submission_id}/stage2/progress",
    response_model=Stage2ProgressResponse,
    summary="Retrieve live Stage 2 processing progress",
)
def get_stage2_progress(
    submission_id: str,
    db: Session = Depends(get_db),
) -> Stage2ProgressResponse:
    submission = _get_submission_or_404(db, submission_id)
    run = _get_latest_stage2_run(db, submission_id)
    st, pct, steps = _compute_stage2_progress(submission, run)

    return Stage2ProgressResponse(
        submission_id=submission.id,
        stage2_run_id=run.id if run else None,
        status=st,
        current_operation=(
            run.current_operation
            if run
            else ("Queued for Stage 2 worker" if st == Stage2Status.QUEUED.value else "Waiting for Stage 1")
        ),
        percentage_completion=pct,
        steps=steps,
        is_temporary_iit_code=run.is_temporary_iit_code if run else False,
        iit_code=run.iit_code if run else None,
        event_code=run.event_code if run else None,
        renamed_files=run.renamed_files if run else 0,
        total_files_inspected=run.total_files_inspected if run else 0,
        total_images_discovered=run.total_images_discovered if run else 0,
        images_analysed=run.images_analysed if run else 0,
        error_message=run.error_message if run else None,
        updated_at=run.updated_at if run else (submission.updated_at or datetime.now(timezone.utc)),
    )


@router.get(
    "/submissions/{submission_id}/stage2/naming",
    response_model=Stage2NamingListResponse,
    summary="List paginated Stage 2 naming convention validation and rename results",
)
def list_stage2_naming_results(
    submission_id: str,
    rename_status: str | None = Query(default=None, alias="status"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
) -> Stage2NamingListResponse:
    _get_submission_or_404(db, submission_id)
    run = _get_latest_stage2_run_or_404(db, submission_id)

    base_stmt = select(FileRenameOperation).where(
        FileRenameOperation.submission_id == submission_id,
        FileRenameOperation.stage2_run_id == run.id,
    )
    if rename_status:
        base_stmt = base_stmt.where(FileRenameOperation.status == rename_status)

    total = db.scalar(select(func.count()).select_from(base_stmt.subquery())) or 0
    rows = list(
        db.scalars(
            base_stmt.order_by(FileRenameOperation.original_path.asc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).all()
    )

    return Stage2NamingListResponse(
        submission_id=submission_id,
        stage2_run_id=run.id,
        iit_code=run.iit_code,
        event_code=run.event_code,
        is_temporary_iit_code=run.is_temporary_iit_code,
        iit_code_note=run.iit_code_note,
        total=int(total),
        page=page,
        page_size=page_size,
        items=[FileRenameOperationSchema.model_validate(r) for r in rows],
    )


@router.get(
    "/submissions/{submission_id}/stage2/naming/{file_id}",
    response_model=Stage2NamingFileDetailResponse,
    summary="Retrieve per-file Stage 2 rename details and audit trail",
)
def get_stage2_naming_file_detail(
    submission_id: str,
    file_id: str,
    db: Session = Depends(get_db),
) -> Stage2NamingFileDetailResponse:
    _get_submission_or_404(db, submission_id)
    run = _get_latest_stage2_run_or_404(db, submission_id)

    rename_rec = db.scalars(
        select(FileRenameOperation).where(
            FileRenameOperation.submission_id == submission_id,
            FileRenameOperation.stage2_run_id == run.id,
            FileRenameOperation.file_id == file_id,
        )
    ).first()
    if rename_rec is None:
        raise SubmissionFileNotFoundError(submission_id, file_id)

    ops = list(
        db.scalars(
            select(FileOperation)
            .where(
                FileOperation.submission_id == submission_id,
                FileOperation.file_id == file_id,
                FileOperation.stage == "stage2",
            )
            .order_by(FileOperation.created_at.asc())
        ).all()
    )

    return Stage2NamingFileDetailResponse(
        submission_id=submission_id,
        rename=FileRenameOperationSchema.model_validate(rename_rec),
        stage2_operations=[FileOperationSchema.model_validate(op) for op in ops],
    )


@router.get(
    "/submissions/{submission_id}/stage2/images",
    response_model=Stage2ImagesListResponse,
    summary="List paginated extracted images and primary source discovery results",
)
def list_stage2_images(
    submission_id: str,
    search_status: str | None = Query(default=None),
    assessable: bool | None = Query(default=None),
    standalone_only: bool = Query(default=False),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
    db: Session = Depends(get_db),
) -> Stage2ImagesListResponse:
    _get_submission_or_404(db, submission_id)
    run = _get_latest_stage2_run_or_404(db, submission_id)
    settings = get_settings()

    stmt = select(ExtractedImage).where(
        ExtractedImage.submission_id == submission_id,
        ExtractedImage.stage2_run_id == run.id,
    )
    if assessable is not None:
        stmt = stmt.where(ExtractedImage.assessable == assessable)
    if standalone_only:
        stmt = stmt.where(ExtractedImage.is_standalone.is_(True))
    if search_status:
        stmt = stmt.join(
            ImageSourceSearchJob,
            ImageSourceSearchJob.extracted_image_id == ExtractedImage.id,
        ).where(ImageSourceSearchJob.search_status == search_status)

    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    images = list(
        db.scalars(
            stmt.order_by(
                ExtractedImage.parent_original_path.asc(),
                ExtractedImage.created_at.asc(),
            )
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).all()
    )

    image_ids = [img.id for img in images]
    jobs = list(
        db.scalars(
            select(ImageSourceSearchJob).where(
                ImageSourceSearchJob.extracted_image_id.in_(image_ids)
            )
        ).all()
        if image_ids
        else []
    )
    jobs_by_img_id = {j.extracted_image_id: j for j in jobs}

    job_ids = [j.id for j in jobs]
    candidates = list(
        db.scalars(
            select(ImageSourceCandidate)
            .where(ImageSourceCandidate.search_job_id.in_(job_ids))
            .order_by(ImageSourceCandidate.rank.asc())
        ).all()
        if job_ids
        else []
    )
    cands_by_job_id: dict[str, list[ImageSourceCandidate]] = {}
    for c in candidates:
        cands_by_job_id.setdefault(c.search_job_id, []).append(c)

    items = [
        _build_extracted_image_payload(
            img,
            jobs_by_img_id.get(img.id),
            cands_by_job_id.get(jobs_by_img_id[img.id].id, [])
            if img.id in jobs_by_img_id
            else [],
            settings.api_v1_prefix,
        )
        for img in images
    ]

    return Stage2ImagesListResponse(
        submission_id=submission_id,
        stage2_run_id=run.id,
        search_provider=run.search_provider,
        provider_configured=run.provider_configured,
        provider_status_message=run.provider_status_message,
        total=int(total),
        page=page,
        page_size=page_size,
        items=items,
    )


@router.get(
    "/submissions/{submission_id}/stage2/images/{image_id}",
    response_model=Stage2ImageDetailResponse,
    summary="Retrieve full per-image source discovery results and audit candidates",
)
def get_stage2_image_detail(
    submission_id: str,
    image_id: str,
    db: Session = Depends(get_db),
) -> Stage2ImageDetailResponse:
    _get_submission_or_404(db, submission_id)
    settings = get_settings()

    img = db.get(ExtractedImage, image_id)
    if img is None or img.submission_id != submission_id:
        raise ExtractedImageNotFoundError(submission_id, image_id)

    job = db.scalars(
        select(ImageSourceSearchJob).where(
            ImageSourceSearchJob.extracted_image_id == img.id
        )
    ).first()
    candidates = (
        list(
            db.scalars(
                select(ImageSourceCandidate)
                .where(ImageSourceCandidate.search_job_id == job.id)
                .order_by(ImageSourceCandidate.rank.asc())
            ).all()
        )
        if job
        else []
    )

    payload = _build_extracted_image_payload(img, job, candidates, settings.api_v1_prefix)
    return Stage2ImageDetailResponse(
        image=payload,
        all_candidates_count=len(candidates),
        internal_audit_candidates=[
            ImageSourceCandidateSchema.model_validate(c) for c in candidates
        ],
    )


@router.get(
    "/submissions/{submission_id}/stage2/images/{image_id}/thumbnail",
    summary="Serve safe thumbnail preview for an extracted Stage 2 image",
)
def get_stage2_image_thumbnail(
    submission_id: str,
    image_id: str,
    db: Session = Depends(get_db),
    storage: StorageManager = Depends(get_storage_manager),
) -> FileResponse:
    _get_submission_or_404(db, submission_id)
    img = db.get(ExtractedImage, image_id)
    if img is None or img.submission_id != submission_id or not img.thumbnail_storage_path:
        raise ExtractedImageNotFoundError(submission_id, image_id)

    disk_path = storage.safe_resolve_under(storage.root, img.thumbnail_storage_path)
    if not disk_path.is_file():
        raise ExtractedImageNotFoundError(submission_id, image_id)

    return FileResponse(path=str(disk_path), media_type="image/jpeg")
