from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
import re

from fastapi import UploadFile

from app.core.config import Settings, get_settings
from app.core.exceptions import StoragePathError, SubmissionValidationError
from app.core.storage import StorageManager
from app.models.submission import UploadMode

CHUNK_SIZE = 1024 * 1024  # 1 MiB streaming chunks


def sanitize_relative_upload_path(raw_path: str) -> str:
    """
    Clean a client-supplied filename or webkitRelativePath while rejecting traversal
    attempts and absolute paths.
    """
    if not raw_path or "\x00" in raw_path:
        raise SubmissionValidationError(
            "Uploaded filename is empty or contains invalid characters.",
            error_code="invalid_upload_filename",
        )

    normalized = raw_path.replace("\\", "/").strip()
    if normalized.startswith("/") or re.match(r"^[A-Za-z]:", normalized):
        raise SubmissionValidationError(
            f"Uploaded path '{raw_path}' must be relative, not absolute.",
            error_code="invalid_upload_path",
            details={"path": raw_path},
        )

    parts: list[str] = []
    for part in PurePosixPath(normalized).parts:
        if part in ("", "."):
            continue
        if part == "..":
            raise SubmissionValidationError(
                f"Uploaded path '{raw_path}' contains forbidden traversal segment '..'.",
                error_code="path_traversal_rejected",
                details={"path": raw_path},
            )
        parts.append(part)

    if not parts:
        raise SubmissionValidationError(
            f"Uploaded path '{raw_path}' does not specify a valid file name.",
            error_code="invalid_upload_filename",
        )

    return "/".join(parts)


def _unique_destination(dest: Path) -> Path:
    if not dest.exists():
        return dest
    stem = dest.stem
    suffix = dest.suffix
    parent = dest.parent
    counter = 2
    while True:
        candidate = parent / f"{stem}__dup{counter}{suffix}"
        if not candidate.exists():
            return candidate
        counter += 1


@dataclass
class UploadSaveResult:
    upload_mode: UploadMode
    original_filename: str
    saved_files: list[Path] = field(default_factory=list)
    total_size_bytes: int = 0
    duplicate_renames: list[dict[str, str]] = field(default_factory=list)
    primary_archive_path: Path | None = None


async def save_uploaded_submission(
    *,
    submission_id: str,
    files: list[UploadFile],
    relative_paths: list[str] | None,
    storage: StorageManager,
    settings: Settings | None = None,
) -> UploadSaveResult:
    """
    Persist uploaded submission files verbatim into `storage/uploads/{submission_id}/original/`.

    Enforces maximum upload size, file count, storage capacity, and path traversal checks.
    Original files written here are never modified by subsequent pipeline stages.
    """
    cfg = settings or get_settings()

    if not files:
        raise SubmissionValidationError(
            "No files were included in the submission upload.",
            error_code="empty_submission",
        )

    if len(files) > cfg.max_file_count:
        raise SubmissionValidationError(
            f"Upload contains {len(files)} files, exceeding the limit of {cfg.max_file_count}.",
            error_code="upload_file_count_exceeded",
            details={"file_count": len(files), "limit": cfg.max_file_count},
        )

    current_usage = storage.current_storage_usage_bytes()
    if current_usage >= cfg.storage_limit_bytes:
        raise SubmissionValidationError(
            f"Storage capacity limit ({cfg.storage_limit_mb} MB) has been reached.",
            status_code=507,
            error_code="storage_limit_exceeded",
        )

    dirs = storage.ensure_submission_directories(submission_id)
    original_root = dirs["original"]

    # Determine upload mode
    effective_paths: list[str] = []
    for idx, upload in enumerate(files):
        candidate_rel = (
            relative_paths[idx]
            if relative_paths and idx < len(relative_paths) and relative_paths[idx].strip()
            else (upload.filename or f"upload_{idx + 1}")
        )
        effective_paths.append(sanitize_relative_upload_path(candidate_rel))

    is_single_zip = (
        len(files) == 1
        and effective_paths[0].lower().endswith(".zip")
        and "/" not in effective_paths[0]
    )
    has_nested_folders = any("/" in rel for rel in effective_paths)

    if is_single_zip:
        upload_mode = UploadMode.ZIP
        display_name = Path(effective_paths[0]).name
    elif has_nested_folders:
        upload_mode = UploadMode.FOLDER
        top_segments = {PurePosixPath(rel).parts[0] for rel in effective_paths}
        display_name = (
            next(iter(top_segments))
            if len(top_segments) == 1
            else f"{len(files)}_files_folder_upload"
        )
    else:
        upload_mode = UploadMode.FILES
        display_name = (
            Path(effective_paths[0]).name
            if len(files) == 1
            else f"{len(files)}_files_upload"
        )

    result = UploadSaveResult(
        upload_mode=upload_mode,
        original_filename=display_name,
    )

    running_bytes = 0
    for upload, rel_path in zip(files, effective_paths):
        try:
            dest_path = storage.safe_resolve_under(original_root, rel_path)
        except StoragePathError as exc:
            raise SubmissionValidationError(
                str(exc),
                error_code="path_traversal_rejected",
                details={"path": rel_path},
            ) from exc

        dest_path.parent.mkdir(parents=True, exist_ok=True)
        if dest_path.exists():
            unique_dest = _unique_destination(dest_path)
            result.duplicate_renames.append(
                {
                    "original": rel_path,
                    "stored_as": unique_dest.relative_to(original_root).as_posix(),
                }
            )
            dest_path = unique_dest

        file_bytes = 0
        with dest_path.open("wb") as out_fh:
            while True:
                chunk = await upload.read(CHUNK_SIZE)
                if not chunk:
                    break
                file_bytes += len(chunk)
                running_bytes += len(chunk)
                if running_bytes > cfg.max_upload_size_bytes:
                    out_fh.close()
                    dest_path.unlink(missing_ok=True)
                    raise SubmissionValidationError(
                        f"Upload exceeds maximum allowed size of {cfg.max_upload_size_mb} MB.",
                        status_code=413,
                        error_code="upload_size_limit_exceeded",
                        details={"max_upload_size_mb": cfg.max_upload_size_mb},
                    )
                if current_usage + running_bytes > cfg.storage_limit_bytes:
                    out_fh.close()
                    dest_path.unlink(missing_ok=True)
                    raise SubmissionValidationError(
                        f"Upload would exceed configured storage limit ({cfg.storage_limit_mb} MB).",
                        status_code=507,
                        error_code="storage_limit_exceeded",
                    )
                out_fh.write(chunk)

        await upload.close()
        result.saved_files.append(dest_path)

    result.total_size_bytes = running_bytes
    if upload_mode == UploadMode.ZIP and result.saved_files:
        result.primary_archive_path = result.saved_files[0]

    return result
