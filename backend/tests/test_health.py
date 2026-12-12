from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.core.competitions import COMPETITION_REGISTRY
from app.core.exceptions import StoragePathError
from app.core.storage import StorageArea, StorageManager
from app.main import app

client = TestClient(app)


def test_root_health_reports_healthy_dependencies() -> None:
    with (
        patch(
            "app.services.health_service.check_database_connectivity",
            return_value=(True, 1.2, "PostgreSQL connection verified"),
        ),
        patch(
            "app.services.health_service.check_redis_connectivity",
            return_value=(True, 0.8, "Redis PING succeeded"),
        ),
        patch(
            "app.services.health_service.get_active_worker_summary",
            return_value=(True, 1, ["submissions"], "1 RQ worker online"),
        ),
    ):
        response = client.get("/health")

    assert response.status_code == 200
    body = response.json()
    assert body["application"]["status"] == "up"
    assert body["status"] == "healthy"
    assert body["dependencies_status"] == "healthy"
    assert body["dependencies"]["database"]["status"] == "healthy"
    assert body["dependencies"]["redis"]["status"] == "healthy"
    assert body["dependencies"]["worker"]["active_workers"] == 1
    assert "X-Request-ID" in response.headers


def test_v1_health_distinguishes_app_up_when_db_down() -> None:
    with (
        patch(
            "app.services.health_service.check_database_connectivity",
            return_value=(False, 2.5, "PostgreSQL connection failed: OperationalError"),
        ),
        patch(
            "app.services.health_service.check_redis_connectivity",
            return_value=(True, 0.7, "Redis PING succeeded"),
        ),
        patch(
            "app.services.health_service.get_active_worker_summary",
            return_value=(True, 1, ["submissions"], "1 RQ worker online"),
        ),
    ):
        response = client.get("/api/v1/health")

    assert response.status_code == 200
    body = response.json()
    assert body["application"]["status"] == "up"
    assert body["status"] == "unhealthy"
    assert body["dependencies_status"] == "unhealthy"
    assert body["dependencies"]["database"]["status"] == "unhealthy"
    assert body["dependencies"]["redis"]["status"] == "healthy"


def test_competition_registry_contains_five_events() -> None:
    assert len(COMPETITION_REGISTRY) == 5


def test_storage_safe_resolve_blocks_traversal(tmp_path) -> None:
    manager = StorageManager(tmp_path)
    manager.ensure_directories()

    safe_file = manager.safe_resolve(StorageArea.UPLOADS, "sub_001", "entry.psd")
    assert str(safe_file).startswith(str(manager.area_path(StorageArea.UPLOADS)))

    try:
        manager.safe_resolve(StorageArea.UPLOADS, "..", "processed", "escape.txt")
        raised = False
    except StoragePathError:
        raised = True
    assert raised


def test_storage_verify_health_concurrent_unique_probes_and_cleanup(tmp_path) -> None:
    manager = StorageManager(tmp_path)
    manager.ensure_directories()

    with ThreadPoolExecutor(max_workers=16) as pool:
        results = list(pool.map(lambda _: manager.verify_health(), range(32)))

    for ok, accessible, _detail in results:
        assert ok is True
        assert set(accessible) == {area.value for area in StorageArea}

    for area in StorageArea:
        leftovers = list(manager.area_path(area).glob(".healthcheck_probe*"))
        assert leftovers == []
