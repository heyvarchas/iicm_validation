import logging

from rq import Queue, Worker

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.core.storage import get_storage_manager
from app.database.init_db import init_db
from app.workers.redis_client import get_redis_connection

logger = logging.getLogger(__name__)


def main() -> None:
    """Start the RQ worker connected to Redis."""
    settings = get_settings()
    configure_logging(settings.log_level)

    storage = get_storage_manager()
    storage.ensure_directories()
    init_db()

    connection = get_redis_connection()
    connection.ping()

    queue_name = settings.rq_default_queue
    queue = Queue(
        name=queue_name,
        connection=connection,
        default_timeout=settings.rq_job_timeout,
    )

    logger.info(
        "Starting RQ worker",
        extra={
            "queue": queue_name,
            "default_timeout_seconds": settings.rq_job_timeout,
            "environment": settings.app_env,
        },
    )

    worker = Worker(queues=[queue], connection=connection)
    worker.work(with_scheduler=False)


if __name__ == "__main__":
    main()
