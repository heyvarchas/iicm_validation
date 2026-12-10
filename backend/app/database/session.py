from collections.abc import Generator
import time

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings

settings = get_settings()

engine: Engine = create_engine(
    settings.database_url,
    pool_pre_ping=True,
    pool_size=5,
    max_overflow=10,
    future=True,
)

SessionLocal = sessionmaker(
    bind=engine,
    autocommit=False,
    autoflush=False,
    expire_on_commit=False,
    class_=Session,
)


def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency yielding a scoped SQLAlchemy session."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def check_database_connectivity() -> tuple[bool, float, str]:
    """Execute a lightweight connectivity check against PostgreSQL."""
    started = time.perf_counter()
    try:
        with engine.connect() as connection:
            result = connection.execute(text("SELECT 1")).scalar_one()
        latency_ms = round((time.perf_counter() - started) * 1000, 2)
        if result == 1:
            return True, latency_ms, "PostgreSQL connection verified"
        return False, latency_ms, "Unexpected PostgreSQL probe response"
    except Exception as exc:
        latency_ms = round((time.perf_counter() - started) * 1000, 2)
        return False, latency_ms, f"PostgreSQL connection failed: {exc.__class__.__name__}"


def dispose_engine() -> None:
    """Cleanly release all pooled database connections on shutdown."""
    engine.dispose()
