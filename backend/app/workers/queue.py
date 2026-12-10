from rq import Queue, Worker

from app.core.config import get_settings
from app.workers.redis_client import get_redis_connection


def get_default_queue() -> Queue:
    """Return the primary RQ queue configured for future long-running audit jobs."""
    settings = get_settings()
    connection = get_redis_connection()
    return Queue(
        name=settings.rq_default_queue,
        connection=connection,
        default_timeout=settings.rq_job_timeout,
    )


def get_active_worker_summary() -> tuple[bool, int, list[str], str]:
    """Inspect Redis for active RQ workers listening on configured queues."""
    settings = get_settings()
    connection = get_redis_connection(socket_connect_timeout=3.0, socket_timeout=3.0)
    try:
        workers = Worker.all(connection=connection)
        active_count = len(workers)
        queues = sorted(
            {queue.name for worker in workers for queue in worker.queues}
        ) or [settings.rq_default_queue]
        if active_count > 0:
            label = "worker" if active_count == 1 else "workers"
            return True, active_count, queues, f"{active_count} RQ {label} online"
        return False, 0, queues, "No active RQ workers registered in Redis"
    except Exception as exc:
        return (
            False,
            0,
            [settings.rq_default_queue],
            f"Unable to inspect RQ workers: {exc.__class__.__name__}",
        )
    finally:
        connection.close()
