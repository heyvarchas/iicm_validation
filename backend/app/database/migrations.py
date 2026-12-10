from datetime import datetime, timezone
import logging

from sqlalchemy import DateTime, String, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Mapped, Session, mapped_column

from app.database.base import Base

logger = logging.getLogger(__name__)

CURRENT_MIGRATION_VERSION = "001_stage2_tables"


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
        if CURRENT_MIGRATION_VERSION not in existing:
            session.add(
                SchemaMigration(
                    version=CURRENT_MIGRATION_VERSION,
                    description=(
                        "Add Stage 2 tables: stage2_runs, file_rename_operations, "
                        "extracted_images, image_source_search_jobs, image_source_candidates"
                    ),
                )
            )
            session.commit()
            applied.append(CURRENT_MIGRATION_VERSION)
            logger.info(
                "Recorded database migration",
                extra={"migration_version": CURRENT_MIGRATION_VERSION},
            )
    return applied
