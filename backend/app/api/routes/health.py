from fastapi import APIRouter

from app.schemas.health import HealthResponse
from app.services.health_service import get_system_health

router = APIRouter(tags=["Health"])


@router.get(
    "/health",
    response_model=HealthResponse,
    summary="System and dependency health status",
    description=(
        "Reports FastAPI application availability separately from PostgreSQL, "
        "Redis, RQ worker, and storage dependency status."
    ),
)
def read_health() -> HealthResponse:
    return get_system_health()
