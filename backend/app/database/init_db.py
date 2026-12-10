import logging

from sqlalchemy.engine import Engine

from app.database.base import Base
from app.database.session import engine as default_engine
import app.models.submission  # noqa: F401  # Ensure ORM models are registered on Base.metadata

logger = logging.getLogger(__name__)


def init_db(bind_engine: Engine | None = None) -> bool:
    """
    Idempotently create all registered SQLAlchemy tables.

    Returns True when initialization succeeds and False if the database is
    currently unreachable (e.g. during isolated unit tests).
    """
    target_engine = bind_engine or default_engine
    try:
        Base.metadata.create_all(bind=target_engine)
        logger.info("Database schema verified/initialized")
        return True
    except Exception as exc:
        logger.warning(
            "Database schema initialization skipped/failed",
            extra={"error": f"{exc.__class__.__name__}: {exc}"},
        )
        return False
