from enum import StrEnum
from pathlib import Path

from app.core.config import get_settings
from app.core.exceptions import StoragePathError


class StorageArea(StrEnum):
    """Dedicated storage namespaces keeping original uploads isolated from processed outputs."""

    UPLOADS = "uploads"
    PROCESSED = "processed"
    REPORTS = "reports"
    TEMP = "temp"


class StorageManager:
    """Manages safe, isolated filesystem paths under STORAGE_ROOT."""

    def __init__(self, root: Path) -> None:
        self.root = root.resolve()

    def area_path(self, area: StorageArea) -> Path:
        return (self.root / area.value).resolve()

    def ensure_directories(self) -> list[str]:
        """Ensure all required storage directories exist and are accessible."""
        created: list[str] = []
        for area in StorageArea:
            target = self.area_path(area)
            target.mkdir(parents=True, exist_ok=True)
            created.append(area.value)
        return created

    def safe_resolve(self, area: StorageArea, *parts: str) -> Path:
        """
        Resolve a path inside a storage area and reject directory traversal attempts.
        Prepared for secure file handling in subsequent iterations.
        """
        base = self.area_path(area)
        candidate = (base.joinpath(*parts)).resolve()
        if candidate != base and base not in candidate.parents:
            raise StoragePathError(
                f"Resolved path escapes permitted storage area '{area.value}'."
            )
        return candidate

    def verify_health(self) -> tuple[bool, list[str], str]:
        """Verify all storage areas exist and are readable/writable."""
        accessible: list[str] = []
        missing_or_unwritable: list[str] = []
        for area in StorageArea:
            path = self.area_path(area)
            if path.is_dir():
                try:
                    probe = path / ".healthcheck_probe"
                    probe.touch(exist_ok=True)
                    probe.unlink(missing_ok=True)
                    accessible.append(area.value)
                except OSError:
                    missing_or_unwritable.append(area.value)
            else:
                missing_or_unwritable.append(area.value)

        if missing_or_unwritable:
            return (
                False,
                accessible,
                f"Storage areas unavailable: {', '.join(missing_or_unwritable)}",
            )
        return True, accessible, "All storage directories accessible and writable"


def get_storage_manager() -> StorageManager:
    return StorageManager(get_settings().storage_root)
