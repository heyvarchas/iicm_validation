import io
import json
from pathlib import Path
import shutil
import subprocess
from unittest.mock import patch
import zipfile

from fastapi.testclient import TestClient
from PIL import Image
from pypdf import PdfWriter
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.storage import StorageManager
from app.database.base import Base
from app.database.session import get_db
from app.main import app
from app.models.submission import FileProcessingOutcome, SubmissionStatus
from app.processing.inspection.file_inspector import compute_sha256
from app.processing.stage1.processor import Stage1Processor
from app.rules.registry import get_rules_registry


def _png_bytes(mode: str = "RGB", size=(64, 48), color=(40, 140, 220)) -> bytes:
    buf = io.BytesIO()
    Image.new(mode, size, color).save(buf, format="PNG")
    return buf.getvalue()


def _jpeg_bytes(size=(64, 48), color=(210, 80, 40)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="JPEG")
    return buf.getvalue()


def _webp_bytes(size=(64, 48), color=(90, 200, 120)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="WEBP")
    return buf.getvalue()


def _pdf_bytes() -> bytes:
    writer = PdfWriter()
    writer.add_blank_page(width=300, height=300)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def _psd_bytes() -> bytes:
    return b"8BPS\x00\x01" + b"\x00" * 64


def _blend_bytes() -> bytes:
    return b"BLENDER-v305" + b"\x00" * 64


def _zip_bytes(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


@pytest.fixture()
def isolated_env(tmp_path: Path):
    """Provide an isolated SQLite DB + temp StorageManager wired into FastAPI TestClient."""
    db_path = tmp_path / "test_stage1.db"
    test_engine = create_engine(
        f"sqlite:///{db_path}",
        connect_args={"check_same_thread": False},
        future=True,
    )
    Base.metadata.create_all(bind=test_engine)
    TestSession = sessionmaker(
        bind=test_engine,
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
    )

    storage = StorageManager(tmp_path / "storage")
    storage.ensure_directories()

    def override_get_db():
        db = TestSession()
        try:
            yield db
        finally:
            db.close()

    def sync_enqueue(submission_id: str) -> str:
        db = TestSession()
        try:
            processor = Stage1Processor(
                storage=storage,
                rules_registry=get_rules_registry(),
            )
            processor.process_submission(db, submission_id)
        finally:
            db.close()
        return f"test_job_{submission_id}"

    app.dependency_overrides[get_db] = override_get_db
    from app.core.storage import get_storage_manager

    app.dependency_overrides[get_storage_manager] = lambda: storage

    with patch("app.api.routes.submissions.enqueue_stage1_job", side_effect=sync_enqueue):
        client = TestClient(app)
        yield client, storage, TestSession

    app.dependency_overrides.clear()
    test_engine.dispose()


def test_e2e_photoshop_battle_rules_unspecified_and_mismatch(isolated_env) -> None:
    client, storage, _ = isolated_env

    payload = _zip_bytes(
        {
            "source.psd": _psd_bytes(),
            "writeup.pdf": _pdf_bytes(),
            "final_artwork.png": _png_bytes(),
            "screenshots/ss_01.png": _png_bytes(),
            # Disguised JPEG named .png -> must record ACTUAL_FORMAT_MISMATCH, NOT convert
            "screenshots/misnamed.png": _jpeg_bytes(),
            "__MACOSX/._source.psd": b"mac junk",
        }
    )

    resp = client.post(
        "/api/v1/submissions",
        data={"competition_id": "photoshop_battle"},
        files=[("files", ("psb_entry.zip", payload, "application/zip"))],
    )
    assert resp.status_code == 201, resp.text
    sub_id = resp.json()["submission"]["id"]

    # Original archive untouched
    orig_zip = storage.submission_original_dir(sub_id) / "psb_entry.zip"
    assert orig_zip.is_file()
    assert orig_zip.read_bytes() == payload

    stage1 = client.get(f"/api/v1/submissions/{sub_id}/stage1").json()
    assert stage1["submission"]["status"] == SubmissionStatus.COMPLETED_WITH_WARNINGS.value
    assert stage1["counts"]["ignored_os_files"] == 1
    assert stage1["counts"]["converted_files"] == 0  # Unspecified images NEVER converted!
    assert stage1["stage2_status"] in {"pending", "queued", "completed", "completed_with_warnings"}
    assert stage1["stage3_status"] == "forthcoming"

    by_path = {f["original_path"]: f for f in stage1["files"]}
    assert by_path["source.psd"]["processing_status"] == FileProcessingOutcome.EXPLICITLY_PERMITTED.value
    assert by_path["writeup.pdf"]["processing_status"] == FileProcessingOutcome.EXPLICITLY_PERMITTED.value
    assert by_path["final_artwork.png"]["processing_status"] == FileProcessingOutcome.UNSPECIFIED.value
    assert by_path["screenshots/ss_01.png"]["processing_status"] == FileProcessingOutcome.UNSPECIFIED.value
    assert by_path["screenshots/misnamed.png"]["processing_status"] == FileProcessingOutcome.ACTUAL_FORMAT_MISMATCH.value
    assert by_path["screenshots/misnamed.png"]["detected_format"] == "jpeg"


def test_e2e_3d_sculpting_never_arbitrarily_converts(isolated_env) -> None:
    client, _, _ = isolated_env

    payload = _zip_bytes(
        {
            "character.blend": _blend_bytes(),
            "renders/isometric_view.png": _png_bytes(),
            "renders/front_view.png": _png_bytes(),
            "renders/side_view.png": _png_bytes(),
            "renders/top_view.png": _png_bytes(),
        }
    )

    resp = client.post(
        "/api/v1/submissions",
        data={"competition_id": "3d_sculpting_battle"},
        files=[("files", ("sculpt.zip", payload, "application/zip"))],
    )
    assert resp.status_code == 201
    sub_id = resp.json()["submission"]["id"]

    stage1 = client.get(f"/api/v1/submissions/{sub_id}/stage1").json()
    assert stage1["counts"]["total_files_inspected"] == 5
    assert stage1["counts"]["converted_files"] == 0
    for f in stage1["files"]:
        assert f["processing_status"] == FileProcessingOutcome.UNSPECIFIED.value


def test_e2e_graphic_design_converts_final_png_to_jpeg_and_downloads_zip(isolated_env) -> None:
    client, storage, _ = isolated_env

    # Transparent PNG final poster should be genuinely converted to .jpeg!
    # Raw stage screenshots should remain UNSPECIFIED and NOT converted!
    payload = _zip_bytes(
        {
            "final_poster.png": _png_bytes(mode="RGBA", size=(100, 80), color=(20, 80, 200, 128)),
            "description.txt": b"Poster concept inspired by Bauhaus geometry.",
            "raw/source.psd": _psd_bytes(),
            "raw/stage_1_screenshot.png": _png_bytes(),
            "broken_extra.png": b"\x89PNG\r\n\x1a\nCORRUPT",
        }
    )

    resp = client.post(
        "/api/v1/submissions",
        data={"competition_id": "graphic_design_competition"},
        files=[("files", ("gdc_entry.zip", payload, "application/zip"))],
    )
    assert resp.status_code == 201
    sub_id = resp.json()["submission"]["id"]

    # Check progress & operations endpoints
    prog = client.get(f"/api/v1/submissions/{sub_id}/progress").json()
    assert prog["percentage_completion"] == 100.0
    assert prog["successful_conversions"] == 1

    files_resp = client.get(f"/api/v1/submissions/{sub_id}/files").json()
    by_path = {f["original_path"]: f for f in files_resp["files"]}

    poster = by_path["final_poster.png"]
    assert poster["processing_status"] == FileProcessingOutcome.CONVERSION_SUCCESSFUL.value
    assert poster["processed_filename"] == "final_poster.jpeg"
    assert poster["processed_format"] == "jpeg"
    assert poster["processed_sha256"] != poster["sha256"]

    # Individual file detail endpoint includes inspect + convert_format operations
    file_detail = client.get(f"/api/v1/submissions/{sub_id}/files/{poster['id']}").json()
    op_types = [op["operation_type"] for op in file_detail["operations"]]
    assert "inspect" in op_types
    assert "convert_format" in op_types

    # Raw PSD compliant, stage screenshot unspecified (not converted), broken png omitted from ZIP
    assert by_path["raw/source.psd"]["processing_status"] == FileProcessingOutcome.EXPLICITLY_PERMITTED.value
    assert by_path["raw/stage_1_screenshot.png"]["processing_status"] == FileProcessingOutcome.UNSPECIFIED.value
    assert by_path["broken_extra.png"]["detection_status"] == "corrupted"
    assert by_path["broken_extra.png"]["included_in_download"] is False

    # Download processed ZIP and inspect contents + manifest
    dl = client.get(f"/api/v1/submissions/{sub_id}/download")
    assert dl.status_code == 200
    assert dl.headers["content-type"] == "application/zip"

    with zipfile.ZipFile(io.BytesIO(dl.content), "r") as zf:
        names = set(zf.namelist())
        assert "stage1_processing_manifest.json" in names
        assert "final_poster.jpeg" in names
        assert "raw/source.psd" in names
        assert "raw/stage_1_screenshot.png" in names
        assert "broken_extra.png" not in names  # corrupted omitted cleanly

        # Verify actual JPEG magic bytes inside downloaded ZIP
        jpeg_bytes = zf.read("final_poster.jpeg")
        assert jpeg_bytes.startswith(b"\xff\xd8\xff")

        # Verify manifest explicitly explains omitted corrupted file
        manifest = json.loads(zf.read("stage1_processing_manifest.json"))
        omitted_paths = [item["original_path"] for item in manifest["omitted_or_failed_files"]]
        assert "broken_extra.png" in omitted_paths

    # Verify original archive remains untouched
    orig_zip = storage.submission_original_dir(sub_id) / "gdc_entry.zip"
    assert compute_sha256(orig_zip) == compute_sha256(
        storage.submission_original_dir(sub_id) / "gdc_entry.zip"
    )
    assert orig_zip.read_bytes() == payload


def test_e2e_design_marathon_converts_webp_to_jpeg(isolated_env) -> None:
    client, _, _ = isolated_env

    payload = _zip_bytes(
        {
            "poster_project/final_poster.webp": _webp_bytes(),
            "poster_project/raw/poster.psd": _psd_bytes(),
            "poster_project/screenshots/laptop1_ss1.png": _png_bytes(),
        }
    )

    resp = client.post(
        "/api/v1/submissions",
        data={"competition_id": "design_marathon"},
        files=[("files", ("dmr.zip", payload, "application/zip"))],
    )
    assert resp.status_code == 201
    sub_id = resp.json()["submission"]["id"]

    stage1 = client.get(f"/api/v1/submissions/{sub_id}/stage1").json()
    by_path = {f["original_path"]: f for f in stage1["files"]}
    assert by_path["poster_project/final_poster.webp"]["processing_status"] == FileProcessingOutcome.CONVERSION_SUCCESSFUL.value
    assert by_path["poster_project/final_poster.webp"]["processed_path"] == "poster_project/final_poster.jpeg"
    assert by_path["poster_project/raw/poster.psd"]["processing_status"] == FileProcessingOutcome.EXPLICITLY_PERMITTED.value
    assert by_path["poster_project/screenshots/laptop1_ss1.png"]["processing_status"] == FileProcessingOutcome.UNSPECIFIED.value


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")
def test_e2e_3d_animation_converts_avi_to_mp4(isolated_env, tmp_path: Path) -> None:
    client, _, _ = isolated_env

    src_avi = tmp_path / "final_anim.avi"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc=duration=1:size=160x120:rate=24",
            "-c:v",
            "mpeg4",
            str(src_avi),
        ],
        check=True,
    )

    payload = _zip_bytes(
        {
            "final_animation.avi": src_avi.read_bytes(),
            "scene.blend": _blend_bytes(),
            "screenshots/stage_1.png": _png_bytes(),
        }
    )

    resp = client.post(
        "/api/v1/submissions",
        data={"competition_id": "3d_animation_competition"},
        files=[("files", ("anim_entry.zip", payload, "application/zip"))],
    )
    assert resp.status_code == 201
    sub_id = resp.json()["submission"]["id"]

    stage1 = client.get(f"/api/v1/submissions/{sub_id}/stage1").json()
    by_path = {f["original_path"]: f for f in stage1["files"]}
    assert by_path["final_animation.avi"]["processing_status"] == FileProcessingOutcome.CONVERSION_SUCCESSFUL.value
    assert by_path["final_animation.avi"]["processed_filename"] == "final_animation.mp4"
    assert by_path["final_animation.avi"]["processed_format"] == "mp4"
    assert by_path["scene.blend"]["processing_status"] == FileProcessingOutcome.UNSPECIFIED.value
    assert by_path["screenshots/stage_1.png"]["processing_status"] == FileProcessingOutcome.UNSPECIFIED.value


def test_e2e_rejected_zip_slip_preserves_original_and_does_not_crash(isolated_env) -> None:
    client, storage, _ = isolated_env

    bad_payload = _zip_bytes({"../../escape.txt": b"evil"})
    resp = client.post(
        "/api/v1/submissions",
        data={"competition_id": "graphic_design_competition"},
        files=[("files", ("evil.zip", bad_payload, "application/zip"))],
    )
    assert resp.status_code == 201
    sub_id = resp.json()["submission"]["id"]

    sub = client.get(f"/api/v1/submissions/{sub_id}").json()
    assert sub["status"] == SubmissionStatus.FAILED.value
    assert "traversal" in (sub["error_message"] or "").lower()

    # Original archive still preserved
    assert (storage.submission_original_dir(sub_id) / "evil.zip").read_bytes() == bad_payload

    # Operations record the archive rejection
    ops = client.get(f"/api/v1/submissions/{sub_id}/operations").json()
    assert any(op["operation_type"] == "archive_extract_rejected" for op in ops["operations"])

    # Download returns 409 Conflict for failed submission
    dl = client.get(f"/api/v1/submissions/{sub_id}/download")
    assert dl.status_code == 409
