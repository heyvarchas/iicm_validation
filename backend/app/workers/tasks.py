"""
Background RQ task definitions for Stage 1 and Stage 2 submission processing.
"""

from datetime import datetime, timezone
import logging

from app.core.config import get_settings
from app.core.storage import get_storage_manager
from app.database.init_db import init_db
from app.database.session import SessionLocal
from app.models.submission import ProcessingEvent, SubmissionStatus
from app.processing.stage1.processor import Stage1Processor
from app.processing.stage2.processor import Stage2Processor
from app.rules.registry import get_rules_registry
from app.workers.queue import get_default_queue

logger = logging.getLogger(__name__)


def worker_heartbeat(source: str = "manual") -> dict[str, str]:
    """Minimal smoke-test task verifying RQ job execution."""
    return {
        "status": "ok",
        "source": source,
        "processed_at": datetime.now(timezone.utc).isoformat(),
    }


def enqueue_stage2_submission_job(submission_id: str) -> str:
    """Enqueue a Stage 2 processing job on Redis/RQ and return its job ID."""
    settings = get_settings()
    queue = get_default_queue()
    job = queue.enqueue(
        run_stage2_submission_job,
        submission_id,
        job_timeout=settings.rq_job_timeout,
        result_ttl=86400,
    )
    return str(job.id)


def run_stage1_submission_job(submission_id: str) -> dict[str, str | int | None]:
    """
    RQ worker entrypoint executing Stage 1 ingestion, safe extraction,
    magic-signature inspection, rule evaluation, and automatic conversion.
    Automatically chains Stage 2 on successful Stage 1 completion.
    """
    init_db()
    storage = get_storage_manager()
    storage.ensure_directories()
    settings = get_settings()
    rules_registry = get_rules_registry()

    processor = Stage1Processor(
        storage=storage,
        rules_registry=rules_registry,
        settings=settings,
    )

    logger.info("RQ worker starting Stage 1 job", extra={"submission_id": submission_id})
    db = SessionLocal()
    stage2_job_id: str | None = None
    try:
        submission = processor.process_submission(db, submission_id)
        logger.info(
            "RQ worker completed Stage 1 job",
            extra={
                "submission_id": submission.id,
                "status": submission.status,
                "total_files": submission.total_files,
                "converted_files": submission.converted_files,
                "failed_conversions": submission.failed_conversions,
            },
        )

        # Automatically chain Stage 2 after Stage 1 completes
        if submission.status in (
            SubmissionStatus.COMPLETED.value,
            SubmissionStatus.COMPLETED_WITH_WARNINGS.value,
        ):
            try:
                stage2_job_id = enqueue_stage2_submission_job(submission.id)
                db.add(
                    ProcessingEvent(
                        submission_id=submission.id,
                        stage="stage2",
                        event_type="stage2_job_enqueued",
                        level="info",
                        message=f"Automatically queued Stage 2 RQ job '{stage2_job_id}' after Stage 1 completion.",
                        details_json={"job_id": stage2_job_id},
                    )
                )
                db.commit()
                logger.info(
                    "Chained Stage 2 job after Stage 1 completion",
                    extra={"submission_id": submission.id, "stage2_job_id": stage2_job_id},
                )
            except Exception as exc:
                logger.exception(
                    "Failed to enqueue Stage 2 job after Stage 1 completion",
                    extra={"submission_id": submission.id},
                )
                db.add(
                    ProcessingEvent(
                        submission_id=submission.id,
                        stage="stage2",
                        event_type="stage2_job_enqueue_failed",
                        level="error",
                        message=f"Failed to enqueue Stage 2 job: {exc.__class__.__name__}: {exc}",
                    )
                )
                db.commit()

        return {
            "submission_id": submission.id,
            "status": submission.status,
            "total_files": submission.total_files,
            "converted_files": submission.converted_files,
            "failed_conversions": submission.failed_conversions,
            "stage2_job_id": stage2_job_id,
        }
    finally:
        db.close()


def run_stage2_submission_job(submission_id: str) -> dict[str, str | int]:
    """
    RQ worker entrypoint executing Stage 2 naming convention validation/renaming,
    image extraction & deduplication, reverse-image source discovery, and
    updated manifest packaging.
    """
    init_db()
    storage = get_storage_manager()
    storage.ensure_directories()
    settings = get_settings()

    processor = Stage2Processor(storage=storage, settings=settings)

    logger.info("RQ worker starting Stage 2 job", extra={"submission_id": submission_id})
    db = SessionLocal()
    try:
        try:
            from rq import get_current_job

            current_job = get_current_job()
            rq_job_id = str(current_job.id) if current_job else None
        except Exception:
            rq_job_id = None

        stage2_run = processor.process_submission(db, submission_id, job_id=rq_job_id)
        logger.info(
            "RQ worker completed Stage 2 job",
            extra={
                "submission_id": submission_id,
                "stage2_run_id": stage2_run.id,
                "status": stage2_run.status,
                "renamed_files": stage2_run.renamed_files,
                "total_images_discovered": stage2_run.total_images_discovered,
            },
        )
        return {
            "submission_id": submission_id,
            "stage2_run_id": stage2_run.id,
            "status": stage2_run.status,
            "renamed_files": stage2_run.renamed_files,
            "total_images_discovered": stage2_run.total_images_discovered,
            "images_with_high_confidence_match": stage2_run.images_with_high_confidence_match,
        }
    finally:
        db.close()
