from dataclasses import dataclass
import hashlib
import io
from pathlib import Path, PurePosixPath
import re
import zipfile

from app.core.config import Settings, get_settings
from app.core.exceptions import (
    EvidenceIntegrityError,
    EvidenceValidationError,
    StoragePathError,
)
from app.models.evidence import EvidenceCategory

try:
    import magic as _libmagic
except Exception:
    _libmagic = None

# Strictly allowed extensions per organizer evidence category
ALLOWED_EXTENSIONS_BY_CATEGORY: dict[EvidenceCategory, frozenset[str]] = {
    EvidenceCategory.SCREENSHOT_TIMESTAMPS: frozenset({".csv", ".xlsx", ".json", ".txt", ".pdf"}),
    EvidenceCategory.PORTAL_SUBMISSION_TIMESTAMPS: frozenset({".csv", ".xlsx", ".json", ".txt", ".pdf"}),
    EvidenceCategory.ALPHA_MAP_PROOF: frozenset(
        {".mp4", ".mov", ".mkv", ".avi", ".webm", ".png", ".jpg", ".jpeg", ".webp", ".pdf", ".zip"}
    ),
    EvidenceCategory.OFFICIAL_STOCK_PACK: frozenset(
        {".zip", ".png", ".jpg", ".jpeg", ".webp", ".tiff", ".tif", ".bmp", ".psd", ".svg", ".pdf"}
    ),
    EvidenceCategory.OFFICIAL_BASE_ANIMATION: frozenset(
        {".mp4", ".mov", ".mkv", ".avi", ".webm", ".blend", ".fbx", ".glb"}
    ),
    EvidenceCategory.MANUAL_EVALUATOR_EVIDENCE: frozenset(
        {
            ".csv",
            ".xlsx",
            ".json",
            ".txt",
            ".pdf",
            ".png",
            ".jpg",
            ".jpeg",
            ".webp",
            ".tiff",
            ".bmp",
            ".mp4",
            ".mov",
            ".mkv",
            ".webm",
            ".zip",
        }
    ),
}

TIMESTAMP_IMPORT_EXTENSIONS: frozenset[str] = frozenset({".csv", ".xlsx"})

# Magic byte prefixes for mismatch detection
_MAGIC_SIGNATURES: list[tuple[bytes, str, str]] = [
    (b"\x89PNG\r\n\x1a\n", "png", "image/png"),
    (b"\xff\xd8\xff", "jpeg", "image/jpeg"),
    (b"%PDF-", "pdf", "application/pdf"),
    (b"8BPS", "psd", "image/vnd.adobe.photoshop"),
    (b"PK\x03\x04", "zip", "application/zip"),
    (b"PK\x05\x06", "zip", "application/zip"),
    (b"GIF87a", "gif", "image/gif"),
    (b"GIF89a", "gif", "image/gif"),
    (b"II*\x00", "tiff", "image/tiff"),
    (b"MM\x00*", "tiff", "image/tiff"),
    (b"BM", "bmp", "image/bmp"),
    (b"BLENDER", "blend", "application/x-blender"),
    (b"glTF", "glb", "model/gltf-binary"),
    (b"\x1a\x45\xdf\xa3", "mkv_webm", "video/x-matroska"),
]

_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._ -]+")


@dataclass(frozen=True)
class ValidatedEvidencePayload:
    sanitized_filename: str
    original_filename: str
    extension: str
    sha256: str
    size_bytes: int
    mime_type: str
    detected_format: str
    metadata_mismatch_warning: str | None = None


def compute_sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def compute_sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def sanitize_evidence_filename(raw_filename: str) -> str:
    """
    Validate and sanitize an uploaded evidence filename.
    Rejects empty names, null bytes, absolute paths, drive letters, and path traversal.
    """
    if not raw_filename or "\x00" in raw_filename:
        raise EvidenceValidationError(
            "Uploaded evidence filename is empty or contains invalid null bytes.",
            error_code="invalid_filename",
        )

    normalized = raw_filename.replace("\\", "/").strip()
    if normalized.startswith("/") or re.match(r"^[A-Za-z]:", normalized):
        raise EvidenceValidationError(
            f"Absolute path '{raw_filename}' is rejected for security.",
            error_code="path_traversal_rejected",
        )

    posix = PurePosixPath(normalized)
    for part in posix.parts:
        if part == "..":
            raise EvidenceValidationError(
                f"Path traversal segment '..' rejected in filename '{raw_filename}'.",
                error_code="path_traversal_rejected",
            )

    basename = posix.name.strip()
    if not basename or basename in (".", ".."):
        raise EvidenceValidationError(
            "Uploaded evidence filename resolved to an empty basename.",
            error_code="invalid_filename",
        )

    cleaned = _SAFE_FILENAME_RE.sub("_", basename).strip(" .")
    if not cleaned:
        raise EvidenceValidationError(
            "Uploaded evidence filename contains no valid characters.",
            error_code="invalid_filename",
        )
    if len(cleaned) > 220:
        stem = PurePosixPath(cleaned).stem[:180]
        ext = PurePosixPath(cleaned).suffix[:32]
        cleaned = f"{stem}{ext}"
    return cleaned


def detect_magic_format(data: bytes, extension: str) -> tuple[str, str]:
    """
    Inspect magic bytes (and libmagic when available) to detect true file format and MIME type.
    """
    ext = extension.lower()
    head = data[:64]

    # MP4 / MOV ISO Base Media container ('ftyp' at offset 4)
    if len(head) >= 12 and head[4:8] == b"ftyp":
        brand = head[8:12]
        if brand == b"qt  ":
            return "mov", "video/quicktime"
        return "mp4", "video/mp4"

    # WebP / AVI RIFF containers
    if len(head) >= 12 and head[:4] == b"RIFF":
        subtype = head[8:12]
        if subtype == b"WEBP":
            return "webp", "image/webp"
        if subtype == b"AVI ":
            return "avi", "video/x-msvideo"

    for sig, fmt, mime in _MAGIC_SIGNATURES:
        if head.startswith(sig):
            if fmt == "zip" and ext == ".xlsx":
                # Confirm OOXML workbook structure rather than arbitrary zip
                if _is_valid_xlsx_zip(data):
                    return (
                        "xlsx",
                        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    )
                return "zip", "application/zip"
            if fmt == "mkv_webm":
                return ("webm", "video/webm") if ext == ".webm" else ("mkv", "video/x-matroska")
            return fmt, mime

    # Text-based formats (.csv, .json, .txt, .svg)
    if ext in (".csv", ".json", ".txt", ".svg"):
        try:
            sample = data[:4096].decode("utf-8-sig")
            if "\x00" not in sample:
                if ext == ".csv":
                    return "csv", "text/csv"
                if ext == ".json":
                    return "json", "application/json"
                if ext == ".svg" and "<svg" in sample.lower():
                    return "svg", "image/svg+xml"
                if ext == ".txt":
                    return "txt", "text/plain"
        except UnicodeDecodeError:
            pass

    if _libmagic is not None:
        try:
            mime = str(_libmagic.from_buffer(data[:8192], mime=True) or "application/octet-stream")
            if mime.startswith("text/"):
                if ext == ".csv":
                    return "csv", "text/csv"
                return "txt", mime
            return mime.split("/")[-1][:32], mime
        except Exception:
            pass

    return "unknown", "application/octet-stream"


def _is_valid_xlsx_zip(data: bytes) -> bool:
    try:
        with zipfile.ZipFile(io.BytesIO(data), "r") as zf:
            names = set(zf.namelist())
            return "[Content_Types].xml" in names and any(
                n.startswith("xl/") for n in names
            )
    except Exception:
        return False


def _check_format_mismatch(ext: str, detected_format: str) -> str | None:
    """
    Detect obvious extension vs magic-signature mismatches (e.g., an executable or PNG
    renamed to .csv, or non-ZIP renamed to .zip/.xlsx).
    """
    ext = ext.lower()
    expected_map: dict[str, set[str]] = {
        ".csv": {"csv", "txt"},
        ".xlsx": {"xlsx"},
        ".zip": {"zip"},
        ".png": {"png"},
        ".jpg": {"jpeg"},
        ".jpeg": {"jpeg"},
        ".webp": {"webp"},
        ".bmp": {"bmp"},
        ".tif": {"tiff"},
        ".tiff": {"tiff"},
        ".pdf": {"pdf"},
        ".psd": {"psd"},
        ".mp4": {"mp4", "mov"},
        ".mov": {"mov", "mp4"},
        ".mkv": {"mkv", "webm"},
        ".webm": {"webm", "mkv"},
        ".avi": {"avi"},
        ".json": {"json", "txt"},
        ".txt": {"txt", "csv"},
        ".svg": {"svg", "txt"},
        ".blend": {"blend", "gzip"},
        ".glb": {"glb"},
    }
    allowed_detected = expected_map.get(ext)
    if allowed_detected and detected_format not in allowed_detected:
        return (
            f"File extension '{ext}' does not match detected file signature '{detected_format}'."
        )
    return None


def validate_zip_archive_security(
    data: bytes,
    *,
    max_files: int,
    max_extracted_bytes: int,
    max_decompression_ratio: float = 100.0,
) -> list[str]:
    """
    Validate a ZIP archive against corruption, path traversal (Zip Slip), symlinks,
    excessive file count, oversized uncompressed payloads, and zip bombs.
    Returns list of validated non-directory member names.
    """
    try:
        zf = zipfile.ZipFile(io.BytesIO(data), "r")
    except (zipfile.BadZipFile, OSError) as exc:
        raise EvidenceValidationError(
            f"Malformed or corrupted ZIP archive: {exc}",
            error_code="malformed_archive",
        ) from exc

    member_names: list[str] = []
    total_uncompressed = 0
    compressed_size = max(len(data), 1)

    with zf:
        for info in zf.infolist():
            name = info.filename
            if "\x00" in name:
                raise EvidenceValidationError(
                    "Archive member contains null byte.",
                    error_code="archive_path_traversal",
                )
            normalized = name.replace("\\", "/")
            if normalized.startswith("/") or re.match(r"^[A-Za-z]:", normalized):
                raise EvidenceValidationError(
                    f"Archive member '{name}' uses an absolute path and was rejected.",
                    error_code="archive_path_traversal",
                )
            parts = PurePosixPath(normalized).parts
            if any(part == ".." for part in parts):
                raise EvidenceValidationError(
                    f"Archive member '{name}' contains path traversal '..' and was rejected.",
                    error_code="archive_path_traversal",
                )

            # Reject symlinks (UNIX mode 0120000 in upper 16 bits of external_attr)
            unix_mode = (info.external_attr >> 16) & 0o170000
            if unix_mode == 0o120000:
                raise EvidenceValidationError(
                    f"Archive member '{name}' is a symbolic link and was rejected.",
                    error_code="archive_symlink_rejected",
                )

            if info.is_dir():
                continue

            # Ignore macOS junk metadata files when counting
            if any(p == "__MACOSX" for p in parts) or PurePosixPath(normalized).name in (
                ".DS_Store",
                "Thumbs.db",
            ):
                continue

            member_names.append(normalized)
            if len(member_names) > max_files:
                raise EvidenceValidationError(
                    f"Archive exceeds maximum allowed file count ({max_files}).",
                    error_code="archive_file_limit_exceeded",
                )

            total_uncompressed += max(info.file_size, 0)
            if total_uncompressed > max_extracted_bytes:
                raise EvidenceValidationError(
                    f"Archive uncompressed payload exceeds maximum limit ({max_extracted_bytes} bytes).",
                    error_code="archive_size_limit_exceeded",
                )

            if info.compress_size > 0 and (info.file_size / info.compress_size) > max_decompression_ratio:
                raise EvidenceValidationError(
                    f"Archive member '{name}' exceeds safe decompression ratio ({max_decompression_ratio}x).",
                    error_code="archive_decompression_ratio_exceeded",
                )

    if total_uncompressed / compressed_size > max_decompression_ratio and total_uncompressed > 10 * 1024 * 1024:
        raise EvidenceValidationError(
            f"Archive overall decompression ratio exceeds safe limit ({max_decompression_ratio}x).",
            error_code="archive_decompression_ratio_exceeded",
        )

    if not member_names:
        raise EvidenceValidationError(
            "Uploaded ZIP archive contains no usable files.",
            error_code="empty_archive",
        )

    return member_names


def validate_evidence_upload(
    *,
    filename: str,
    data: bytes,
    category: EvidenceCategory,
    settings: Settings | None = None,
    strict_timestamp_import: bool = False,
    expected_sha256: str | None = None,
) -> ValidatedEvidencePayload:
    """
    Perform full security and format validation on an uploaded organizer evidence file.
    Protects against path traversal, empty/oversized files, unsupported formats,
    malformed archives, hash mismatches, and mismatched metadata/extensions.
    """
    cfg = settings or get_settings()
    sanitized = sanitize_evidence_filename(filename)
    ext = PurePosixPath(sanitized).suffix.lower()

    if not data:
        raise EvidenceValidationError(
            "Uploaded evidence file is empty (0 bytes).",
            error_code="empty_file",
        )

    if len(data) > cfg.evidence_max_upload_size_bytes:
        raise EvidenceValidationError(
            f"Uploaded evidence file ({len(data)} bytes) exceeds maximum limit of "
            f"{cfg.evidence_max_upload_size_mb} MB.",
            status_code=413,
            error_code="file_too_large",
            details={"size_bytes": len(data), "max_bytes": cfg.evidence_max_upload_size_bytes},
        )

    allowed_exts = (
        TIMESTAMP_IMPORT_EXTENSIONS
        if strict_timestamp_import
        else ALLOWED_EXTENSIONS_BY_CATEGORY[category]
    )
    if ext not in allowed_exts:
        raise EvidenceValidationError(
            f"File format '{ext or '(none)'}' is not supported for evidence category "
            f"'{category.value}'. Supported extensions: {', '.join(sorted(allowed_exts))}.",
            error_code="unsupported_format",
            details={"extension": ext, "allowed_extensions": sorted(allowed_exts)},
        )

    detected_fmt, mime_type = detect_magic_format(data, ext)
    mismatch_warning = _check_format_mismatch(ext, detected_fmt)

    # Strictly reject mismatched binary/archive/spreadsheet formats
    if mismatch_warning is not None and ext in (".csv", ".xlsx", ".zip", ".pdf", ".mp4", ".mov", ".png", ".jpg", ".jpeg"):
        raise EvidenceValidationError(
            f"Mismatched file metadata/signature detected: {mismatch_warning}",
            error_code="format_signature_mismatch",
            details={"extension": ext, "detected_format": detected_fmt},
        )

    if ext == ".zip":
        validate_zip_archive_security(
            data,
            max_files=cfg.evidence_max_pack_files,
            max_extracted_bytes=cfg.evidence_max_pack_extracted_bytes,
            max_decompression_ratio=cfg.max_decompression_ratio,
        )

    if ext == ".xlsx":
        # Validate OOXML ZIP safety as well
        validate_zip_archive_security(
            data,
            max_files=500,
            max_extracted_bytes=128 * 1024 * 1024,
            max_decompression_ratio=max(cfg.max_decompression_ratio, 200.0),
        )

    sha256 = compute_sha256_bytes(data)

    if expected_sha256 is not None:
        cleaned_expected = expected_sha256.strip().lower()
        if cleaned_expected and cleaned_expected != sha256:
            raise EvidenceValidationError(
                "Provided SHA-256 digest does not match uploaded file contents.",
                error_code="sha256_mismatch",
                details={"expected_sha256": cleaned_expected, "actual_sha256": sha256},
            )

    return ValidatedEvidencePayload(
        sanitized_filename=sanitized,
        original_filename=filename,
        extension=ext,
        sha256=sha256,
        size_bytes=len(data),
        mime_type=mime_type,
        detected_format=detected_fmt,
        metadata_mismatch_warning=mismatch_warning,
    )


def verify_stored_file_integrity(
    *,
    evidence_id: str,
    disk_path: Path,
    expected_sha256: str,
) -> str:
    """
    Recompute SHA-256 of an immutable stored evidence file and raise EvidenceIntegrityError
    if the file is missing or its digest no longer matches the recorded SHA-256.
    """
    if not disk_path.is_file():
        raise EvidenceIntegrityError(evidence_id, expected_sha256, actual_sha256=None)
    actual = compute_sha256_file(disk_path)
    if actual != expected_sha256:
        raise EvidenceIntegrityError(evidence_id, expected_sha256, actual_sha256=actual)
    return actual


def write_immutable_file(target_dir: Path, filename: str, data: bytes) -> Path:
    """
    Write original evidence bytes strictly once without ever overwriting an existing file.
    """
    target_dir.mkdir(parents=True, exist_ok=True)
    target = (target_dir / filename).resolve()
    resolved_dir = target_dir.resolve()
    if resolved_dir not in target.parents:
        raise StoragePathError("Evidence target path escaped immutable original directory.")
    if target.exists():
        raise EvidenceValidationError(
            "Immutable original evidence file already exists and cannot be overwritten.",
            status_code=409,
            error_code="immutable_file_exists",
        )
    # Write atomically with exclusive creation ('xb') so originals are never overwritten
    with target.open("xb") as fh:
        fh.write(data)
    return target
