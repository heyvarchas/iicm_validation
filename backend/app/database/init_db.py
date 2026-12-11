import logging

from sqlalchemy.engine import Engine

from app.database.base import Base
from app.database.migrations import apply_migrations
from app.database.session import engine as default_engine
import app.models.compliance  # noqa: F401  # Ensure Itch 6 compliance ORM models are registered on Base.metadata
import app.models.evidence  # noqa: F401  # Ensure Itch 7 organizer evidence ORM models are registered on Base.metadata
import app.models.stage2  # noqa: F401  # Ensure Stage 2 ORM models are registered on Base.metadata
import app.models.stage5  # noqa: F401  # Ensure Stage 5 ORM models are registered on Base.metadata
import app.models.submission  # noqa: F401  # Ensure ORM models are registered on Base.metadata

logger = logging.getLogger(__name__)


def init_db(bind_engine: Engine | None = None) -> bool:
    """
    Idempotently create all registered SQLAlchemy tables and record schema migrations.

    Returns True when initialization succeeds and False if the database is
    currently unreachable (e.g. during isolated unit tests).
    """
    target_engine = bind_engine or default_engine
    try:
        Base.metadata.create_all(bind=target_engine)
        apply_migrations(target_engine)
        logger.info("Database schema verified/initialized")
        return True
    except Exception as exc:
        logger.warning(
            "Database schema initialization skipped/failed",
            extra={"error": f"{exc.__class__.__name__}: {exc}"},
        )
        return False
