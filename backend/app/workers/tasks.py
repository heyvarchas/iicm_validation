"""
Background RQ task definitions for submission processing.
"""

from datetime import datetime, timezone
import logging

from app.core.config import get_settings
from app.core.storage import get_storage_manager
from app.database.init_db import init_db
from app.database.session import SessionLocal
from app.processing.stage1.processor import Stage1Processor
from app.rules.registry import get_rules_registry

logger = logging.getLogger(__name__)


def worker_heartbeat(source: str = "manual") -> dict[str, str]:
    """Minimal smoke-test task verifying RQ job execution."""
    return {
        "status": "ok",
        "source": source,
        "processed_at": datetime.now(timezone.utc).isoformat(),
    }


def run_stage1_submission_job(submission_id: str) -> dict[str, str | int]:
    """
    RQ worker entrypoint executing Stage 1 ingestion, safe extraction,
    magic-signature inspection, rule evaluation, and automatic conversion.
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
        return {
            "submission_id": submission.id,
            "status": submission.status,
            "total_files": submission.total_files,
            "converted_files": submission.converted_files,
            "failed_conversions": submission.failed_conversions,
        }
    finally:
        db.close()
