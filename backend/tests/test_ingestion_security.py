import asyncio
import io
from pathlib import Path
import stat
import zipfile

from fastapi import UploadFile
import pytest

from app.core.config import Settings
from app.core.exceptions import ArchiveSecurityError, SubmissionValidationError
from app.core.storage import StorageManager
from app.processing.ingestion.archive_extractor import SecureArchiveExtractor
from app.processing.ingestion.upload_handler import save_uploaded_submission


def _make_settings(**overrides) -> Settings:
    return Settings(**overrides)


def test_valid_zip_extraction_ignores_os_metadata(tmp_path: Path) -> None:
    storage = StorageManager(tmp_path / "storage")
    storage.ensure_directories()
    extractor = SecureArchiveExtractor(storage, _make_settings())

    zip_path = tmp_path / "valid.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("project/final.txt", "hello world")
        zf.writestr("__MACOSX/project/._final.txt", "junk")
        zf.writestr("project/.DS_Store", "junk")
        zf.writestr("project/Thumbs.db", "junk")

    dest = tmp_path / "out"
    res = extractor.extract_zip(zip_path, dest)

    assert len(res.extracted_files) == 1
    assert res.extracted_files[0].name == "final.txt"
    assert len(res.ignored_os_files) == 3
    assert (dest / "project" / "final.txt").read_text() == "hello world"


def test_zip_slip_path_traversal_rejected(tmp_path: Path) -> None:
    storage = StorageManager(tmp_path / "storage")
    storage.ensure_directories()
    extractor = SecureArchiveExtractor(storage, _make_settings())

    zip_path = tmp_path / "zipslip.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("../../evil.txt", "pwned")

    with pytest.raises(ArchiveSecurityError) as exc_info:
        extractor.extract_zip(zip_path, tmp_path / "out")

    assert exc_info.value.error_code == "archive_path_traversal"
    assert not (tmp_path / "evil.txt").exists()


def test_zip_absolute_path_rejected(tmp_path: Path) -> None:
    storage = StorageManager(tmp_path / "storage")
    storage.ensure_directories()
    extractor = SecureArchiveExtractor(storage, _make_settings())

    zip_path = tmp_path / "abs.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("/etc/passwd", "root:x:0:0")

    with pytest.raises(ArchiveSecurityError) as exc_info:
        extractor.extract_zip(zip_path, tmp_path / "out")

    assert exc_info.value.error_code == "archive_absolute_path"


def test_zip_symlink_rejected(tmp_path: Path) -> None:
    storage = StorageManager(tmp_path / "storage")
    storage.ensure_directories()
    extractor = SecureArchiveExtractor(storage, _make_settings())

    zip_path = tmp_path / "symlink.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        info = zipfile.ZipInfo("link.txt")
        info.create_system = 3  # Unix
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        zf.writestr(info, "/etc/passwd")

    with pytest.raises(ArchiveSecurityError) as exc_info:
        extractor.extract_zip(zip_path, tmp_path / "out")

    assert exc_info.value.error_code == "archive_symlink_rejected"


def test_malformed_zip_rejected(tmp_path: Path) -> None:
    storage = StorageManager(tmp_path / "storage")
    storage.ensure_directories()
    extractor = SecureArchiveExtractor(storage, _make_settings())

    bad_zip = tmp_path / "corrupt.zip"
    bad_zip.write_bytes(b"not a real zip archive at all")

    with pytest.raises(ArchiveSecurityError) as exc_info:
        extractor.extract_zip(bad_zip, tmp_path / "out")

    assert exc_info.value.error_code == "archive_malformed"


def test_zip_bomb_high_decompression_ratio_rejected(tmp_path: Path) -> None:
    storage = StorageManager(tmp_path / "storage")
    storage.ensure_directories()
    extractor = SecureArchiveExtractor(
        storage, _make_settings(max_decompression_ratio=20.0)
    )

    bomb_zip = tmp_path / "bomb.zip"
    # 2 MiB of zeros compresses > 500x in DEFLATE
    with zipfile.ZipFile(bomb_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("zeros.bin", b"\x00" * (2 * 1024 * 1024))

    with pytest.raises(ArchiveSecurityError) as exc_info:
        extractor.extract_zip(bomb_zip, tmp_path / "out")

    assert exc_info.value.error_code == "archive_bomb_detected"


def test_zip_excessive_file_count_rejected(tmp_path: Path) -> None:
    storage = StorageManager(tmp_path / "storage")
    storage.ensure_directories()
    extractor = SecureArchiveExtractor(storage, _make_settings(max_file_count=5))

    many_zip = tmp_path / "many.zip"
    with zipfile.ZipFile(many_zip, "w") as zf:
        for i in range(8):
            zf.writestr(f"file_{i}.txt", f"content {i}")

    with pytest.raises(ArchiveSecurityError) as exc_info:
        extractor.extract_zip(many_zip, tmp_path / "out")

    assert exc_info.value.error_code == "archive_file_count_exceeded"


def test_nested_zip_policies_and_depth_limit(tmp_path: Path) -> None:
    storage = StorageManager(tmp_path / "storage")
    storage.ensure_directories()

    # Create 2 levels of nesting: outer -> mid -> inner -> leaf.txt
    inner_buf = io.BytesIO()
    with zipfile.ZipFile(inner_buf, "w") as zf:
        zf.writestr("leaf.txt", "deep payload")

    mid_buf = io.BytesIO()
    with zipfile.ZipFile(mid_buf, "w") as zf:
        zf.writestr("inner.zip", inner_buf.getvalue())

    outer_path = tmp_path / "outer.zip"
    with zipfile.ZipFile(outer_path, "w") as zf:
        zf.writestr("mid.zip", mid_buf.getvalue())

    # 1. Depth limit 1 rejects depth 2
    extractor_shallow = SecureArchiveExtractor(
        storage, _make_settings(nested_archive_policy="extract_limited", max_archive_nesting_depth=1)
    )
    with pytest.raises(ArchiveSecurityError) as exc_info:
        extractor_shallow.extract_zip(outer_path, tmp_path / "out_shallow")
    assert exc_info.value.error_code == "excessive_archive_nesting"

    # 2. Depth limit 2 succeeds
    extractor_ok = SecureArchiveExtractor(
        storage, _make_settings(nested_archive_policy="extract_limited", max_archive_nesting_depth=2)
    )
    res_ok = extractor_ok.extract_zip(outer_path, tmp_path / "out_ok")
    assert len(res_ok.extracted_files) == 1
    assert res_ok.extracted_files[0].name == "leaf.txt"
    assert res_ok.max_depth_reached == 2

    # 3. Policy "reject" blocks nested archives immediately
    extractor_reject = SecureArchiveExtractor(
        storage, _make_settings(nested_archive_policy="reject")
    )
    with pytest.raises(ArchiveSecurityError) as exc_reject:
        extractor_reject.extract_zip(outer_path, tmp_path / "out_reject")
    assert exc_reject.value.error_code == "nested_archive_rejected"

    # 4. Policy "keep_as_file" retains mid.zip without extracting it
    extractor_keep = SecureArchiveExtractor(
        storage, _make_settings(nested_archive_policy="keep_as_file")
    )
    res_keep = extractor_keep.extract_zip(outer_path, tmp_path / "out_keep")
    assert len(res_keep.extracted_files) == 1
    assert res_keep.extracted_files[0].name == "mid.zip"


def test_upload_handler_multi_file_folder_duplicates_and_empty(tmp_path: Path) -> None:
    storage = StorageManager(tmp_path / "storage")
    storage.ensure_directories()
    settings = _make_settings()

    # Empty upload rejected
    with pytest.raises(SubmissionValidationError) as exc_empty:
        asyncio.run(
            save_uploaded_submission(
                submission_id="sub_empty001",
                files=[],
                relative_paths=None,
                storage=storage,
                settings=settings,
            )
        )
    assert exc_empty.value.error_code == "empty_submission"

    # Duplicate filenames safely disambiguated without overwrite
    f1 = UploadFile(filename="design.png", file=io.BytesIO(b"first"))
    f2 = UploadFile(filename="design.png", file=io.BytesIO(b"second"))
    res_dup = asyncio.run(
        save_uploaded_submission(
            submission_id="sub_dup00001",
            files=[f1, f2],
            relative_paths=["design.png", "design.png"],
            storage=storage,
            settings=settings,
        )
    )
    assert len(res_dup.saved_files) == 2
    assert len(res_dup.duplicate_renames) == 1
    assert res_dup.saved_files[0].read_bytes() == b"first"
    assert res_dup.saved_files[1].read_bytes() == b"second"

    # Nested folder upload preserves directory structure
    nf1 = UploadFile(filename="poster.png", file=io.BytesIO(b"img1"))
    nf2 = UploadFile(filename="stage1.png", file=io.BytesIO(b"img2"))
    res_folder = asyncio.run(
        save_uploaded_submission(
            submission_id="sub_fold0001",
            files=[nf1, nf2],
            relative_paths=["team_kgp/poster.png", "team_kgp/raw/stage1.png"],
            storage=storage,
            settings=settings,
        )
    )
    assert res_folder.upload_mode.value == "folder"
    assert (storage.submission_original_dir("sub_fold0001") / "team_kgp" / "raw" / "stage1.png").is_file()

    # Path traversal in relative_paths rejected
    bad = UploadFile(filename="ok.txt", file=io.BytesIO(b"x"))
    with pytest.raises(SubmissionValidationError) as exc_trav:
        asyncio.run(
            save_uploaded_submission(
                submission_id="sub_trav0001",
                files=[bad],
                relative_paths=["../escape.txt"],
                storage=storage,
                settings=settings,
            )
        )
    assert exc_trav.value.error_code == "path_traversal_rejected"
