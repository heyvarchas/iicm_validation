from enum import StrEnum
from pathlib import Path, PurePosixPath
import os
import re
import uuid

from app.core.config import get_settings
from app.core.exceptions import StoragePathError

_SUBMISSION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{4,64}$")


class StorageArea(StrEnum):
    """Dedicated storage namespaces keeping original uploads and organizer evidence isolated from processed outputs."""

    UPLOADS = "uploads"
    PROCESSED = "processed"
    REPORTS = "reports"
    TEMP = "temp"
    EVIDENCE = "evidence"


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

    def _validate_submission_id(self, submission_id: str) -> str:
        if not _SUBMISSION_ID_RE.match(submission_id):
            raise StoragePathError(
                f"Invalid submission identifier '{submission_id}' for storage path."
            )
        return submission_id

    def safe_resolve(self, area: StorageArea, *parts: str) -> Path:
        """
        Resolve a path inside a storage area and reject directory traversal attempts.
        """
        base = self.area_path(area)
        candidate = (base.joinpath(*parts)).resolve()
        if candidate != base and base not in candidate.parents:
            raise StoragePathError(
                f"Resolved path escapes permitted storage area '{area.value}'."
            )
        return candidate

    def safe_resolve_under(self, base_dir: Path, relative_path: str) -> Path:
        """
        Resolve a relative POSIX-style path strictly inside `base_dir`, rejecting
        absolute paths, drive letters, null bytes, and directory traversal segments.
        """
        if not relative_path or "\x00" in relative_path:
            raise StoragePathError("Empty or null-byte path is not allowed.")

        normalized = relative_path.replace("\\", "/")
        if normalized.startswith("/") or re.match(r"^[A-Za-z]:", normalized):
            raise StoragePathError(
                f"Absolute path '{relative_path}' is not permitted."
            )

        posix = PurePosixPath(normalized)
        clean_parts: list[str] = []
        for part in posix.parts:
            if part in ("", "."):
                continue
            if part == "..":
                raise StoragePathError(
                    f"Path traversal segment '..' rejected in '{relative_path}'."
                )
            clean_parts.append(part)

        if not clean_parts:
            raise StoragePathError(f"Path '{relative_path}' resolves to empty location.")

        resolved_base = base_dir.resolve()
        candidate = resolved_base.joinpath(*clean_parts).resolve()
        if candidate != resolved_base and resolved_base not in candidate.parents:
            raise StoragePathError(
                f"Resolved path '{relative_path}' escapes target directory."
            )
        return candidate

    def submission_original_dir(self, submission_id: str) -> Path:
        sid = self._validate_submission_id(submission_id)
        return self.safe_resolve(StorageArea.UPLOADS, sid, "original")

    def submission_stage1_dir(self, submission_id: str) -> Path:
        sid = self._validate_submission_id(submission_id)
        return self.safe_resolve(StorageArea.PROCESSED, sid, "stage1")

    def submission_stage2_dir(self, submission_id: str) -> Path:
        sid = self._validate_submission_id(submission_id)
        return self.safe_resolve(StorageArea.PROCESSED, sid, "stage2")

    def submission_stage2_images_dir(self, submission_id: str) -> Path:
        sid = self._validate_submission_id(submission_id)
        return self.safe_resolve(StorageArea.PROCESSED, sid, "stage2_images")

    def submission_reports_dir(self, submission_id: str) -> Path:
        sid = self._validate_submission_id(submission_id)
        return self.safe_resolve(StorageArea.REPORTS, sid)

    def submission_temp_dir(self, submission_id: str) -> Path:
        sid = self._validate_submission_id(submission_id)
        return self.safe_resolve(StorageArea.TEMP, sid)

    def submission_stage5_temp_dir(self, submission_id: str) -> Path:
        sid = self._validate_submission_id(submission_id)
        return self.safe_resolve(StorageArea.TEMP, sid, "stage5")

    def _validate_evidence_id(self, evidence_id: str) -> str:
        if not _SUBMISSION_ID_RE.match(evidence_id):
            raise StoragePathError(
                f"Invalid evidence identifier '{evidence_id}' for storage path."
            )
        return evidence_id

    def evidence_original_dir(self, evidence_id: str) -> Path:
        eid = self._validate_evidence_id(evidence_id)
        return self.safe_resolve(StorageArea.EVIDENCE, eid, "original")

    def evidence_extracted_dir(self, evidence_id: str) -> Path:
        eid = self._validate_evidence_id(evidence_id)
        return self.safe_resolve(StorageArea.EVIDENCE, eid, "extracted")

    def ensure_evidence_directories(self, evidence_id: str) -> dict[str, Path]:
        """Create isolated per-evidence immutable original and extracted asset directories."""
        paths = {
            "original": self.evidence_original_dir(evidence_id),
            "extracted": self.evidence_extracted_dir(evidence_id),
        }
        for path in paths.values():
            path.mkdir(parents=True, exist_ok=True)
        return paths

    def ensure_submission_directories(self, submission_id: str) -> dict[str, Path]:
        """Create isolated per-submission directories across all four storage areas."""
        paths = {
            "original": self.submission_original_dir(submission_id),
            "stage1": self.submission_stage1_dir(submission_id),
            "stage2": self.submission_stage2_dir(submission_id),
            "stage2_images": self.submission_stage2_images_dir(submission_id),
            "reports": self.submission_reports_dir(submission_id),
            "temp": self.submission_temp_dir(submission_id),
        }
        for path in paths.values():
            path.mkdir(parents=True, exist_ok=True)
        return paths

    def current_storage_usage_bytes(self) -> int:
        """Compute total byte footprint under STORAGE_ROOT."""
        total = 0
        for dirpath, _dirnames, filenames in os.walk(self.root):
            for name in filenames:
                file_path = Path(dirpath) / name
                try:
                    if not file_path.is_symlink():
                        total += file_path.stat().st_size
                except OSError:
                    continue
        return total

    def verify_health(self) -> tuple[bool, list[str], str]:
        """Verify all storage areas exist and are readable/writable."""
        accessible: list[str] = []
        missing_or_unwritable: list[str] = []
        for area in StorageArea:
            path = self.area_path(area)
            if path.is_dir():
                probe = path / f".healthcheck_probe_{uuid.uuid4().hex}"
                try:
                    probe.touch(exist_ok=False)
                    accessible.append(area.value)
                except OSError:
                    missing_or_unwritable.append(area.value)
                finally:
                    try:
                        probe.unlink(missing_ok=True)
                    except OSError:
                        pass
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
