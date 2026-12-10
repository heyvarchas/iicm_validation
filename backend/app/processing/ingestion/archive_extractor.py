from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
import re
import stat
import zipfile
import zlib

from app.core.config import Settings, get_settings
from app.core.exceptions import ArchiveSecurityError, StoragePathError
from app.core.storage import StorageManager

CHUNK_SIZE = 65536
RATIO_CHECK_MIN_BYTES = 16 * 1024  # Avoid false positives on tiny metadata files

# ZIP-based container formats that are single documents/projects, NOT nested ZIP archives
ZIP_BASED_DOCUMENT_EXTENSIONS = frozenset(
    {
        ".docx",
        ".xlsx",
        ".pptx",
        ".odt",
        ".ods",
        ".odp",
        ".epub",
        ".kra",
        ".ora",
        ".3mf",
        ".jar",
        ".apk",
        ".pages",
        ".numbers",
        ".key",
    }
)

OS_METADATA_FILENAMES = frozenset(
    {
        ".ds_store",
        "thumbs.db",
        "desktop.ini",
        ".localized",
        "icon\r",
    }
)


def is_os_metadata_path(relative_path: str) -> bool:
    """Return True for macOS/Windows archive junk such as __MACOSX, .DS_Store, and ._ files."""
    normalized = relative_path.replace("\\", "/").strip("/")
    if not normalized:
        return True
    parts = [p for p in PurePosixPath(normalized).parts if p not in ("", ".")]
    if not parts:
        return True
    for part in parts:
        lower = part.lower()
        if lower == "__macosx":
            return True
    filename = parts[-1]
    lower_name = filename.lower()
    if lower_name in OS_METADATA_FILENAMES or filename.startswith("._"):
        return True
    return False


def _validate_member_path(member_name: str) -> list[str]:
    """Validate and normalize a ZIP entry path, rejecting traversal and absolute paths."""
    if not member_name or "\x00" in member_name:
        raise ArchiveSecurityError(
            "Archive contains an empty or null-byte entry path.",
            reason_code="archive_invalid_path",
            details={"member": member_name},
        )

    normalized = member_name.replace("\\", "/")
    if normalized.startswith("/") or re.match(r"^[A-Za-z]:", normalized):
        raise ArchiveSecurityError(
            f"Archive entry '{member_name}' uses an absolute path, which is prohibited.",
            reason_code="archive_absolute_path",
            details={"member": member_name},
        )

    posix = PurePosixPath(normalized)
    clean_parts: list[str] = []
    for part in posix.parts:
        if part in ("", "."):
            continue
        if part == "..":
            raise ArchiveSecurityError(
                f"Archive entry '{member_name}' attempts path traversal (Zip Slip).",
                reason_code="archive_path_traversal",
                details={"member": member_name},
            )
        clean_parts.append(part)

    return clean_parts


def _is_symlink_or_special(info: zipfile.ZipInfo) -> bool:
    """Detect symlinks and special device files stored in ZIP Unix external attributes."""
    unix_mode = info.external_attr >> 16
    if unix_mode == 0:
        return False
    if stat.S_ISLNK(unix_mode):
        return True
    if (
        stat.S_ISCHR(unix_mode)
        or stat.S_ISBLK(unix_mode)
        or stat.S_ISFIFO(unix_mode)
        or stat.S_ISSOCK(unix_mode)
    ):
        return True
    return False


def _looks_like_zip_archive(file_path: Path) -> bool:
    """Return True if a file is a genuine nested ZIP archive (excluding Office/OOXML docs)."""
    ext = file_path.suffix.lower()
    if ext in ZIP_BASED_DOCUMENT_EXTENSIONS:
        return False
    if ext == ".zip":
        return True
    try:
        with file_path.open("rb") as fh:
            header = fh.read(4)
        return header in (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")
    except OSError:
        return False


def _disambiguate_path(target_path: Path) -> Path:
    """Ensure duplicate paths never silently overwrite an existing extracted file."""
    if not target_path.exists():
        return target_path
    stem = target_path.stem
    suffix = target_path.suffix
    parent = target_path.parent
    counter = 2
    while True:
        candidate = parent / f"{stem}__dup{counter}{suffix}"
        if not candidate.exists():
            return candidate
        counter += 1


@dataclass
class ExtractionResult:
    extracted_files: list[Path] = field(default_factory=list)
    ignored_os_files: list[str] = field(default_factory=list)
    nested_archives_detected: list[str] = field(default_factory=list)
    nested_archives_extracted: list[str] = field(default_factory=list)
    duplicate_paths_renamed: list[dict[str, str]] = field(default_factory=list)
    total_extracted_bytes: int = 0
    max_depth_reached: int = 0


class SecureArchiveExtractor:
    """
    Safely extracts untrusted ZIP archives into an isolated staging directory
    with Zip Slip, symlink, archive bomb, file count, and nesting protections.
    """

    def __init__(
        self,
        storage: StorageManager,
        settings: Settings | None = None,
    ) -> None:
        self.storage = storage
        self.settings = settings or get_settings()

    def extract_zip(
        self,
        archive_path: Path,
        destination_dir: Path,
    ) -> ExtractionResult:
        """
        Validate and extract `archive_path` strictly inside `destination_dir`.
        Raises `ArchiveSecurityError` on any security or policy violation.
        """
        destination_dir.mkdir(parents=True, exist_ok=True)
        result = ExtractionResult()
        self._extract_recursive(
            archive_path=archive_path,
            destination_dir=destination_dir.resolve(),
            prefix_dir=destination_dir.resolve(),
            depth=0,
            result=result,
        )
        return result

    def _extract_recursive(
        self,
        *,
        archive_path: Path,
        destination_dir: Path,
        prefix_dir: Path,
        depth: int,
        result: ExtractionResult,
    ) -> None:
        result.max_depth_reached = max(result.max_depth_reached, depth)

        if not zipfile.is_zipfile(archive_path):
            raise ArchiveSecurityError(
                f"File '{archive_path.name}' is not a valid ZIP archive or is corrupted.",
                reason_code="archive_malformed",
                details={"filename": archive_path.name},
            )

        try:
            zf = zipfile.ZipFile(archive_path, "r")
        except (zipfile.BadZipFile, OSError, EOFError, zlib.error) as exc:
            raise ArchiveSecurityError(
                f"Unable to open ZIP archive '{archive_path.name}': {exc}",
                reason_code="archive_malformed",
                details={"filename": archive_path.name, "error": str(exc)},
            ) from exc

        nested_to_process: list[tuple[Path, str]] = []

        with zf:
            infos = zf.infolist()

            for info in infos:
                # 1. Reject encrypted archive members
                if info.flag_bits & 0x1:
                    raise ArchiveSecurityError(
                        f"Archive entry '{info.filename}' is encrypted and cannot be inspected safely.",
                        reason_code="archive_encrypted",
                        details={"member": info.filename},
                    )

                # 2. Reject symlinks and special device entries
                if _is_symlink_or_special(info):
                    raise ArchiveSecurityError(
                        f"Archive entry '{info.filename}' is a symbolic link or special file, which is prohibited.",
                        reason_code="archive_symlink_rejected",
                        details={"member": info.filename},
                    )

                # 3. Validate member path against traversal & absolute paths
                clean_parts = _validate_member_path(info.filename)
                if not clean_parts:
                    continue

                rel_posix = "/".join(clean_parts)

                # 4. Ignore OS metadata entries while recording count
                if is_os_metadata_path(rel_posix):
                    if not info.is_dir():
                        result.ignored_os_files.append(rel_posix)
                    continue

                # 5. Directory entry
                if info.is_dir():
                    try:
                        dir_target = self.storage.safe_resolve_under(prefix_dir, rel_posix)
                    except StoragePathError as exc:
                        raise ArchiveSecurityError(
                            str(exc),
                            reason_code="archive_path_traversal",
                            details={"member": info.filename},
                        ) from exc
                    dir_target.mkdir(parents=True, exist_ok=True)
                    continue

                # 6. Check declared size and compression ratio (pre-read zip bomb guard)
                if (
                    result.total_extracted_bytes + info.file_size
                    > self.settings.max_extracted_size_bytes
                ):
                    raise ArchiveSecurityError(
                        (
                            f"Archive exceeds maximum allowed extracted size of "
                            f"{self.settings.max_extracted_size_mb} MB."
                        ),
                        reason_code="archive_size_limit_exceeded",
                        details={
                            "member": info.filename,
                            "declared_size": info.file_size,
                            "max_extracted_size_bytes": self.settings.max_extracted_size_bytes,
                        },
                    )

                if info.file_size >= RATIO_CHECK_MIN_BYTES:
                    if info.compress_size == 0:
                        raise ArchiveSecurityError(
                            f"Archive entry '{info.filename}' has suspicious zero compressed size (possible ZIP bomb).",
                            reason_code="archive_bomb_detected",
                            details={"member": info.filename},
                        )
                    declared_ratio = info.file_size / info.compress_size
                    if declared_ratio > self.settings.max_decompression_ratio:
                        raise ArchiveSecurityError(
                            (
                                f"Archive entry '{info.filename}' exceeds maximum decompression ratio "
                                f"({declared_ratio:.1f}x > {self.settings.max_decompression_ratio:.1f}x)."
                            ),
                            reason_code="archive_bomb_detected",
                            details={
                                "member": info.filename,
                                "ratio": round(declared_ratio, 2),
                                "limit": self.settings.max_decompression_ratio,
                            },
                        )

                # 7. Check file count limit
                if len(result.extracted_files) + 1 > self.settings.max_file_count:
                    raise ArchiveSecurityError(
                        (
                            f"Archive exceeds maximum allowed file count of "
                            f"{self.settings.max_file_count} files."
                        ),
                        reason_code="archive_file_count_exceeded",
                        details={"max_file_count": self.settings.max_file_count},
                    )

                # 8. Resolve safe destination path strictly inside prefix_dir & destination_dir
                try:
                    target_path = self.storage.safe_resolve_under(prefix_dir, rel_posix)
                    if destination_dir != target_path and destination_dir not in target_path.parents:
                        raise StoragePathError("Target escapes extraction root.")
                except StoragePathError as exc:
                    raise ArchiveSecurityError(
                        str(exc),
                        reason_code="archive_path_traversal",
                        details={"member": info.filename},
                    ) from exc

                target_path.parent.mkdir(parents=True, exist_ok=True)
                if target_path.exists():
                    new_target = _disambiguate_path(target_path)
                    result.duplicate_paths_renamed.append(
                        {
                            "original": rel_posix,
                            "stored_as": new_target.relative_to(destination_dir).as_posix(),
                        }
                    )
                    target_path = new_target

                # 9. Stream member bytes while enforcing ACTUAL decompressed size and ratio
                actual_written = 0
                try:
                    with zf.open(info, "r") as src, target_path.open("wb") as dst:
                        while True:
                            chunk = src.read(CHUNK_SIZE)
                            if not chunk:
                                break
                            actual_written += len(chunk)
                            if (
                                result.total_extracted_bytes + actual_written
                                > self.settings.max_extracted_size_bytes
                            ):
                                dst.close()
                                target_path.unlink(missing_ok=True)
                                raise ArchiveSecurityError(
                                    (
                                        f"Actual decompressed data exceeded maximum limit of "
                                        f"{self.settings.max_extracted_size_mb} MB."
                                    ),
                                    reason_code="archive_size_limit_exceeded",
                                    details={"member": info.filename},
                                )
                            if (
                                actual_written >= RATIO_CHECK_MIN_BYTES
                                and info.compress_size > 0
                                and (actual_written / info.compress_size)
                                > self.settings.max_decompression_ratio
                            ):
                                dst.close()
                                target_path.unlink(missing_ok=True)
                                raise ArchiveSecurityError(
                                    (
                                        f"Actual decompression ratio for '{info.filename}' exceeded "
                                        f"{self.settings.max_decompression_ratio:.1f}x (possible ZIP bomb)."
                                    ),
                                    reason_code="archive_bomb_detected",
                                    details={"member": info.filename},
                                )
                            dst.write(chunk)
                except ArchiveSecurityError:
                    raise
                except (zipfile.BadZipFile, zlib.error, RuntimeError, EOFError, OSError) as exc:
                    target_path.unlink(missing_ok=True)
                    raise ArchiveSecurityError(
                        f"Archive member '{info.filename}' is corrupted or unreadable: {exc}",
                        reason_code="archive_malformed",
                        details={"member": info.filename, "error": str(exc)},
                    ) from exc

                result.total_extracted_bytes += actual_written

                # 10. Detect nested ZIP archives and apply configured recursion policy
                if _looks_like_zip_archive(target_path):
                    nested_rel = target_path.relative_to(destination_dir).as_posix()
                    result.nested_archives_detected.append(nested_rel)
                    policy = self.settings.nested_archive_policy.strip().lower()

                    if policy == "reject":
                        raise ArchiveSecurityError(
                            f"Nested ZIP archive '{nested_rel}' is disallowed by nested archive policy.",
                            reason_code="nested_archive_rejected",
                            details={"nested_archive": nested_rel, "policy": policy},
                        )
                    if policy == "extract_limited":
                        if depth + 1 > self.settings.max_archive_nesting_depth:
                            raise ArchiveSecurityError(
                                (
                                    f"Nested archive '{nested_rel}' exceeds maximum archive nesting "
                                    f"depth of {self.settings.max_archive_nesting_depth}."
                                ),
                                reason_code="excessive_archive_nesting",
                                details={
                                    "nested_archive": nested_rel,
                                    "depth": depth + 1,
                                    "max_depth": self.settings.max_archive_nesting_depth,
                                },
                            )
                        nested_to_process.append((target_path, nested_rel))
                        continue
                    # policy == "keep_as_file": fall through and retain in inventory

                result.extracted_files.append(target_path)

        # Recursively extract queued nested archives into dedicated sibling subdirectories
        for nested_path, nested_rel in nested_to_process:
            nested_dir = nested_path.parent / f"{nested_path.stem}_extracted"
            nested_dir.mkdir(parents=True, exist_ok=True)
            result.nested_archives_extracted.append(nested_rel)
            self._extract_recursive(
                archive_path=nested_path,
                destination_dir=destination_dir,
                prefix_dir=nested_dir,
                depth=depth + 1,
                result=result,
            )
            # Remove the intermediate extracted nested zip from temp staging (original ZIP remains immutable!)
            nested_path.unlink(missing_ok=True)
