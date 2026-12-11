from datetime import datetime, timezone
import logging

from sqlalchemy import DateTime, String, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Mapped, Session, mapped_column

from app.database.base import Base

logger = logging.getLogger(__name__)

CURRENT_MIGRATION_VERSION = "004_itch7_organizer_evidence_tables"

MIGRATIONS: list[tuple[str, str]] = [
    (
        "001_stage2_tables",
        (
            "Add Stage 2 tables: stage2_runs, file_rename_operations, "
            "extracted_images, image_source_search_jobs, image_source_candidates"
        ),
    ),
    (
        "002_stage5_ai_assessment_tables",
        (
            "Add Stage 5 AI assessment tables: stage5_runs, ai_assessment_runs, "
            "ai_assessment_metrics, ai_assessment_evidence, ai_assessment_engines"
        ),
    ),
    (
        "003_itch6_compliance_tables",
        (
            "Add Itch 6 compliance evaluation tables: compliance_evaluation_runs, "
            "rule_evaluations, compliance_evidence, human_reviews"
        ),
    ),
    (
        "004_itch7_organizer_evidence_tables",
        (
            "Add Itch 7 organizer evidence tables: organizer_evidence, "
            "organizer_timestamp_records, organizer_asset_files, evidence_audit_logs"
        ),
    ),
]


class SchemaMigration(Base):
    """Lightweight migration ledger recording applied database schema versions."""

    __tablename__ = "schema_migrations"

    version: Mapped[str] = mapped_column(String(128), primary_key=True)
    description: Mapped[str] = mapped_column(String(255), nullable=False)
    applied_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )


def apply_migrations(bind_engine: Engine) -> list[str]:
    """
    Ensure all ORM tables exist and record applied schema migrations idempotently.
    Works seamlessly across both PostgreSQL and SQLite test engines.
    """
    Base.metadata.create_all(bind=bind_engine)

    applied: list[str] = []
    with Session(bind_engine) as session:
        existing = set(session.scalars(select(SchemaMigration.version)).all())
        for version, description in MIGRATIONS:
            if version not in existing:
                session.add(
                    SchemaMigration(
                        version=version,
                        description=description,
                    )
                )
                applied.append(version)
                logger.info(
                    "Recorded database migration",
                    extra={"migration_version": version},
                )
        if applied:
            session.commit()
    return applied
