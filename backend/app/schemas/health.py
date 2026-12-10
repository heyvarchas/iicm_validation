from datetime import datetime
from typing import Literal

from pydantic import BaseModel

HealthState = Literal["healthy", "degraded", "unhealthy"]
ApplicationState = Literal["up"]


class ApplicationHealth(BaseModel):
    name: str
    status: ApplicationState
    version: str
    environment: str


class DependencyStatus(BaseModel):
    status: HealthState
    latency_ms: float | None = None
    detail: str


class WorkerDependencyStatus(DependencyStatus):
    active_workers: int
    queues: list[str]


class StorageDependencyStatus(DependencyStatus):
    directories: list[str]


class DependenciesHealth(BaseModel):
    database: DependencyStatus
    redis: DependencyStatus
    worker: WorkerDependencyStatus
    storage: StorageDependencyStatus


class HealthResponse(BaseModel):
    status: HealthState
    application: ApplicationHealth
    dependencies_status: HealthState
    dependencies: DependenciesHealth
    timestamp: datetime
