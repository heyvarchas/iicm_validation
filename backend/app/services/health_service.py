from app.core.config import get_settings
from app.core.storage import get_storage_manager
from app.database.session import check_database_connectivity
from app.schemas.health import (
    ApplicationHealth,
    DependenciesHealth,
    DependencyStatus,
    HealthResponse,
    HealthState,
    StorageDependencyStatus,
    WorkerDependencyStatus,
)
from app.utils.time import utc_now
from app.workers.queue import get_active_worker_summary
from app.workers.redis_client import check_redis_connectivity


def get_system_health() -> HealthResponse:
    """
    Evaluate application availability independently from external dependencies.

    If the FastAPI process can build this response, ``application.status`` is ``"up"``.
    Overall ``status`` and ``dependencies_status`` degrade cleanly when PostgreSQL,
    Redis, RQ worker, or storage checks fail.
    """
    settings = get_settings()

    db_ok, db_latency, db_detail = check_database_connectivity()
    redis_ok, redis_latency, redis_detail = check_redis_connectivity()
    worker_ok, worker_count, worker_queues, worker_detail = get_active_worker_summary()
    storage_ok, storage_dirs, storage_detail = get_storage_manager().verify_health()

    dependencies = DependenciesHealth(
        database=DependencyStatus(
            status="healthy" if db_ok else "unhealthy",
            latency_ms=db_latency,
            detail=db_detail,
        ),
        redis=DependencyStatus(
            status="healthy" if redis_ok else "unhealthy",
            latency_ms=redis_latency,
            detail=redis_detail,
        ),
        worker=WorkerDependencyStatus(
            status="healthy" if worker_ok else "degraded",
            active_workers=worker_count,
            queues=worker_queues,
            detail=worker_detail,
        ),
        storage=StorageDependencyStatus(
            status="healthy" if storage_ok else "unhealthy",
            directories=storage_dirs,
            detail=storage_detail,
        ),
    )

    core_deps_ok = db_ok and redis_ok and storage_ok
    if core_deps_ok and worker_ok:
        dependencies_status: HealthState = "healthy"
    elif core_deps_ok:
        dependencies_status = "degraded"
    else:
        dependencies_status = "unhealthy"

    return HealthResponse(
        status=dependencies_status,
        application=ApplicationHealth(
            name=settings.app_name,
            status="up",
            version=settings.app_version,
            environment=settings.app_env,
        ),
        dependencies_status=dependencies_status,
        dependencies=dependencies,
        timestamp=utc_now(),
    )
