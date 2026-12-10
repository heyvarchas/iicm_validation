import io
import json
from pathlib import Path
import shutil
import struct
import subprocess
from unittest.mock import patch
import zipfile

from fastapi.testclient import TestClient
from PIL import Image, ImageDraw
from pypdf import PdfReader, PdfWriter
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.config import Settings
from app.core.storage import StorageManager, get_storage_manager
from app.database.base import Base
from app.database.session import get_db
from app.main import app
from app.models.stage2 import ImageSearchStatus, Stage2Status
from app.processing.image_source_discovery import (
    ProviderCallStatus,
    ProviderCandidate,
    ProviderSearchResult,
    ReverseImageSearchProvider,
)
from app.processing.stage1.processor import Stage1Processor
from app.processing.stage2.processor import Stage2Processor
from app.rules.registry import get_rules_registry


def _make_img(color: tuple[int, int, int], *, fmt: str = "PNG", size=(120, 90)) -> bytes:
    img = Image.new("RGB", size, color)
    draw = ImageDraw.Draw(img)
    draw.rectangle([10, 10, size[0] // 2, size[1] // 2], fill=(255 - color[0], 220, 60))
    buf = io.BytesIO()
    img.save(buf, format=fmt)
    return buf.getvalue()


def _make_pdf_with_image(img_bytes: bytes) -> bytes:
    pil = Image.open(io.BytesIO(img_bytes)).convert("RGB")
    tmp = io.BytesIO()
    pil.save(tmp, format="PDF")
    tmp.seek(0)
    writer = PdfWriter()
    writer.add_page(PdfReader(tmp).pages[0])
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def _make_blend_with_packed_png(png_bytes: bytes) -> bytes:
    header = b"BLENDER-v305"
    bhead = struct.pack("<4sIQII", b"DATA", len(png_bytes), 0x2000, 0, 1)
    end = struct.pack("<4sIQII", b"ENDB", 0, 0, 0, 0)
    return header + bhead + png_bytes + end


def _zip_bytes(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


class MockReverseSearchProvider(ReverseImageSearchProvider):
    """Deterministic mocked reverse-image provider for E2E pipeline tests."""

    provider_name = "mock_google_vision"

    def __init__(self) -> None:
        self.call_count = 0

    def is_configured(self) -> tuple[bool, str]:
        return True, "Mock reverse-image provider active for automated E2E testing."

    def search_image(self, image_path: Path, *, mime_type: str | None = None) -> ProviderSearchResult:
        self.call_count += 1
        # Alternate between 2 high-confidence matches and no-reliable-match
        if self.call_count % 2 == 1:
            return ProviderSearchResult(
                provider_name="google_vision",
                status=ProviderCallStatus.OK,
                candidates=[
                    ProviderCandidate(
                        source_page_url=f"https://www.artstation.com/artwork/ref-{self.call_count}",
                        matched_image_url=f"https://cdn.artstation.com/img-{self.call_count}.jpg",
                        page_title=f"Reference Artwork {self.call_count}",
                        match_type="full_matching_image",
                        provider_rank=1,
                        evidence={"corroborated_in_top_level_matches": True},
                    ),
                    ProviderCandidate(
                        source_page_url=f"https://unsplash.com/photos/ref-{self.call_count}",
                        matched_image_url=f"https://images.unsplash.com/photo-{self.call_count}.jpg",
                        page_title=f"Unsplash Source {self.call_count}",
                        match_type="full_matching_image",
                        provider_rank=2,
                        evidence={"corroborated_in_top_level_matches": False},
                    ),
                ],
            )
        return ProviderSearchResult(
            provider_name="google_vision",
            status=ProviderCallStatus.OK,
            candidates=[
                ProviderCandidate(
                    source_page_url="https://example.org/weak-similar",
                    match_type="visually_similar_image",
                    provider_rank=1,
                )
            ],
        )


def _build_e2e_env(tmp_path: Path, *, settings: Settings | None = None, provider=None):
    db_path = tmp_path / "e2e_stage2.db"
    engine = create_engine(
        f"sqlite:///{db_path}",
        connect_args={"check_same_thread": False},
        future=True,
    )
    Base.metadata.create_all(bind=engine)
    TestSession = sessionmaker(bind=engine, autocommit=False, autoflush=False, expire_on_commit=False)

    storage = StorageManager(tmp_path / "storage")
    storage.ensure_directories()
    active_settings = settings or Settings(iit_code="47", iit_code_status="confirmed")
    active_provider = provider or MockReverseSearchProvider()

    def override_get_db():
        db = TestSession()
        try:
            yield db
        finally:
            db.close()

    def sync_stage1_and_stage2(submission_id: str) -> str:
        db = TestSession()
        try:
            s1 = Stage1Processor(
                storage=storage,
                rules_registry=get_rules_registry(),
                settings=active_settings,
            )
            sub = s1.process_submission(db, submission_id)
            if sub.status in ("completed", "completed_with_warnings"):
                s2 = Stage2Processor(
                    storage=storage,
                    settings=active_settings,
                    provider=active_provider,
                )
                s2.process_submission(db, submission_id, job_id=f"s2_job_{submission_id}")
        finally:
            db.close()
        return f"job_{submission_id}"

    def sync_stage2_only(submission_id: str) -> str:
        db = TestSession()
        try:
            s2 = Stage2Processor(
                storage=storage,
                settings=active_settings,
                provider=active_provider,
            )
            s2.process_submission(db, submission_id, job_id=f"s2_rerun_{submission_id}")
        finally:
            db.close()
        return f"s2_rerun_{submission_id}"

    return engine, storage, active_provider, override_get_db, sync_stage1_and_stage2, sync_stage2_only


def test_e2e_submission_a_photoshop_battle_full_stage1_and_stage2(tmp_path: Path) -> None:
    engine, storage, mock_prov, override_db, sync_all, sync_s2 = _build_e2e_env(tmp_path)

    ref_img = _make_img((30, 120, 210), fmt="PNG")
    ss1 = _make_img((200, 60, 40), fmt="PNG")
    ss2 = _make_img((50, 190, 90), fmt="JPEG")
    pdf_doc = _make_pdf_with_image(ref_img)  # Embeds an exact copy of ref_img in PDF!

    payload = _zip_bytes(
        {
            "final.psd": b"8BPS\x00\x01" + b"\x00" * 64,
            "writeup.pdf": pdf_doc,
            "screenshots/screenshot_01.png": ss1,
            "screenshots/47_PSB_screenshot_02.jpg": ss2,  # already compliant
            "references/ref_skyline.png": ref_img,
        }
    )

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_storage_manager] = lambda: storage
    try:
        with (
            patch("app.api.routes.submissions.enqueue_stage1_job", side_effect=sync_all),
            patch("app.api.routes.stage2.enqueue_stage2_submission_job", side_effect=sync_s2),
        ):
            client = TestClient(app)

            # Upload submission A
            resp = client.post(
                "/api/v1/submissions",
                data={"competition_id": "photoshop_battle"},
                files=[("files", ("psb_submission.zip", payload, "application/zip"))],
            )
            assert resp.status_code == 201, resp.text
            sub_id = resp.json()["submission"]["id"]

            # Stage 1 summary confirms Stage 2 ran and completed
            s1 = client.get(f"/api/v1/submissions/{sub_id}/stage1").json()
            assert s1["counts"]["total_files_inspected"] == 5
            assert s1["stage2_status"] in (
                Stage2Status.COMPLETED.value,
                Stage2Status.COMPLETED_WITH_WARNINGS.value,
            )

            # Stage 2 summary
            s2 = client.get(f"/api/v1/submissions/{sub_id}/stage2").json()
            assert s2["run"]["iit_code"] == "47"
            assert s2["run"]["event_code"] == "PSB"
            assert s2["run"]["is_temporary_iit_code"] is False
            assert s2["naming_counts"]["total_files_inspected"] == 5
            assert s2["naming_counts"]["already_compliant_files"] == 1
            assert s2["naming_counts"]["renamed_files"] == 4
            assert s2["naming_counts"]["failed_renames"] == 0
            assert s2["image_counts"]["total_images_discovered"] >= 5  # 3 standalone + 1 pdf + 1 psd notice
            assert s2["image_counts"]["images_with_high_confidence_match"] >= 1
            assert s2["image_counts"]["images_no_reliable_match"] >= 1

            # Naming endpoint verifies exact paths
            naming = client.get(f"/api/v1/submissions/{sub_id}/stage2/naming").json()
            final_paths = {item["original_path"]: item["final_path"] for item in naming["items"]}
            assert final_paths == {
                "final.psd": "47_PSB_final.psd",
                "writeup.pdf": "47_PSB_writeup.pdf",
                "screenshots/screenshot_01.png": "screenshots/47_PSB_screenshot_01.png",
                "screenshots/47_PSB_screenshot_02.jpg": "screenshots/47_PSB_screenshot_02.jpg",
                "references/ref_skyline.png": "references/47_PSB_ref_skyline.png",
            }

            # Images endpoint & thumbnail serving
            images_resp = client.get(f"/api/v1/submissions/{sub_id}/stage2/images").json()
            assert images_resp["total"] >= 5
            assessable_img = next(i for i in images_resp["items"] if i["assessable"])
            assert assessable_img["thumbnail_url"] is not None
            thumb = client.get(assessable_img["thumbnail_url"])
            assert thumb.status_code == 200
            assert thumb.headers["content-type"] == "image/jpeg"

            # Per-image detail endpoint
            detail = client.get(
                f"/api/v1/submissions/{sub_id}/stage2/images/{assessable_img['id']}"
            ).json()
            assert detail["image"]["id"] == assessable_img["id"]

            # Re-run Stage 2 -> proves idempotency (all 5 compliant, zero double prefixes!)
            rerun = client.post(f"/api/v1/submissions/{sub_id}/stage2/run")
            assert rerun.status_code == 202
            s2_after = client.get(f"/api/v1/submissions/{sub_id}/stage2").json()
            assert s2_after["run"]["run_number"] == 2
            assert s2_after["naming_counts"]["already_compliant_files"] == 5
            assert s2_after["naming_counts"]["renamed_files"] == 0

            # Download final ZIP -> verify renamed files + stage2 manifest + untouched original
            dl = client.get(f"/api/v1/submissions/{sub_id}/download")
            assert dl.status_code == 200
            with zipfile.ZipFile(io.BytesIO(dl.content), "r") as zf:
                names = set(zf.namelist())
                assert "stage2_processing_manifest.json" in names
                assert "stage1_processing_manifest.json" in names
                assert "47_PSB_final.psd" in names
                assert "47_PSB_writeup.pdf" in names
                assert "screenshots/47_PSB_screenshot_01.png" in names
                assert "screenshots/47_PSB_screenshot_02.jpg" in names
                assert "references/47_PSB_ref_skyline.png" in names
                assert not any("47_PSB_47_PSB_" in n for n in names)

                manifest = json.loads(zf.read("stage2_processing_manifest.json"))
                assert manifest["naming_convention"]["iit_code"] == "47"
                assert manifest["naming_convention"]["event_code"] == "PSB"
                assert len(manifest["path_mapping"]) == 5

            # Original uploaded archive remains byte-for-byte unchanged
            orig_zip = storage.submission_original_dir(sub_id) / "psb_submission.zip"
            assert orig_zip.read_bytes() == payload

            # Audit trail contains both stage1 and stage2 operations
            ops = client.get(f"/api/v1/submissions/{sub_id}/operations").json()["operations"]
            stages_present = {op["stage"] for op in ops}
            assert "stage1" in stages_present
            assert "stage2" in stages_present
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_e2e_submission_b_3d_sculpting_blender_and_temporary_iit_code(tmp_path: Path) -> None:
    temp_settings = Settings(
        iit_code="47",
        temporary_iit_code="37",
        temporary_iit_code_competitions="design_marathon,3d_sculpting_battle",
    )
    engine, storage, _, override_db, sync_all, sync_s2 = _build_e2e_env(
        tmp_path, settings=temp_settings
    )

    tex_png = _make_img((180, 90, 200), fmt="PNG")
    render_front = _make_img((40, 170, 140), fmt="PNG")
    render_iso = _make_img((220, 150, 40), fmt="PNG")

    payload = _zip_bytes(
        {
            "character_sculpt.blend": _make_blend_with_packed_png(tex_png),
            "renders/render_front.png": render_front,
            "renders/render_iso.png": render_iso,
            "notes/declaration.txt": b"No external brushes used.",
        }
    )

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_storage_manager] = lambda: storage
    try:
        with (
            patch("app.api.routes.submissions.enqueue_stage1_job", side_effect=sync_all),
            patch("app.api.routes.stage2.enqueue_stage2_submission_job", side_effect=sync_s2),
        ):
            client = TestClient(app)
            resp = client.post(
                "/api/v1/submissions",
                data={"competition_id": "3d_sculpting_battle"},
                files=[("files", ("sculpt_sub.zip", payload, "application/zip"))],
            )
            assert resp.status_code == 201
            sub_id = resp.json()["submission"]["id"]

            s2 = client.get(f"/api/v1/submissions/{sub_id}/stage2").json()
            assert s2["run"]["iit_code"] == "37"
            assert s2["run"]["is_temporary_iit_code"] is True
            assert s2["run"]["event_code"] == "3DS"

            # Every file in the submission uses fixed temporary IIT code 37
            naming = client.get(f"/api/v1/submissions/{sub_id}/stage2/naming").json()
            assert len(naming["items"]) == 4
            for item in naming["items"]:
                assert item["iit_code"] == "37"
                assert item["is_temporary_iit_code"] is True
                assert item["final_filename"].startswith("37_3DS_")

            # Stage 2 rerun persists 37 and stays idempotent (no 37_3DS_37_3DS_!)
            rerun = client.post(f"/api/v1/submissions/{sub_id}/stage2/run")
            assert rerun.status_code == 202
            s2_rerun = client.get(f"/api/v1/submissions/{sub_id}/stage2").json()
            assert s2_rerun["run"]["iit_code"] == "37"
            assert s2_rerun["run"]["is_temporary_iit_code"] is True
            assert s2_rerun["naming_counts"]["already_compliant_files"] == 4
            assert s2_rerun["naming_counts"]["renamed_files"] == 0

            # Manifest explicitly marks TEMPORARY
            dl = client.get(f"/api/v1/submissions/{sub_id}/download")
            assert dl.status_code == 200
            with zipfile.ZipFile(io.BytesIO(dl.content), "r") as zf:
                manifest = json.loads(zf.read("stage2_processing_manifest.json"))
                assert manifest["naming_convention"]["iit_code"] == "37"
                assert manifest["naming_convention"]["iit_code_label"] == "TEMPORARY"
                assert manifest["naming_convention"]["is_temporary_iit_code"] is True
                assert "37_3DS_character_sculpt.blend" in zf.namelist()
                assert "renders/37_3DS_render_front.png" in zf.namelist()

            # Verify packed texture from .blend + 2 rendered images were all discovered
            imgs = client.get(f"/api/v1/submissions/{sub_id}/stage2/images").json()["items"]
            methods = {i["extraction_method"] for i in imgs}
            assert "blend_packed_extractor" in methods
            assert "standalone_image" in methods
            assert len(imgs) == 3
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")
def test_e2e_submission_c_online_3d_animation_mp4_project_and_screenshots(tmp_path: Path) -> None:
    engine, storage, _, override_db, sync_all, _ = _build_e2e_env(tmp_path)

    mp4_path = tmp_path / "animation_final.mp4"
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
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(mp4_path),
        ],
        check=True,
    )

    payload = _zip_bytes(
        {
            "animation_final.mp4": mp4_path.read_bytes(),
            "project/scene.blend": b"BLENDER-v305" + b"\x00" * 64,
            "screenshots/progress_01.png": _make_img((90, 120, 230)),
            "screenshots/progress_02.png": _make_img((230, 110, 80)),
        }
    )

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_storage_manager] = lambda: storage
    try:
        with patch("app.api.routes.submissions.enqueue_stage1_job", side_effect=sync_all):
            client = TestClient(app)
            resp = client.post(
                "/api/v1/submissions",
                data={"competition_id": "3d_animation_competition"},
                files=[("files", ("o3da_entry.zip", payload, "application/zip"))],
            )
            assert resp.status_code == 201
            sub_id = resp.json()["submission"]["id"]

            naming = client.get(f"/api/v1/submissions/{sub_id}/stage2/naming").json()
            final_paths = {i["original_path"]: i["final_path"] for i in naming["items"]}
            assert final_paths["animation_final.mp4"] == "47_O3DA_animation_final.mp4"
            assert final_paths["project/scene.blend"] == "project/47_O3DA_scene.blend"
            assert final_paths["screenshots/progress_01.png"] == "screenshots/47_O3DA_progress_01.png"
            assert final_paths["screenshots/progress_02.png"] == "screenshots/47_O3DA_progress_02.png"

            # Verify MP4 video frames were NOT extracted as image targets, while both screenshots were
            imgs = client.get(f"/api/v1/submissions/{sub_id}/stage2/images").json()["items"]
            parent_paths = {i["parent_original_path"] for i in imgs}
            assert "animation_final.mp4" not in parent_paths
            assert "screenshots/progress_01.png" in parent_paths
            assert "screenshots/progress_02.png" in parent_paths
            # Stub .blend with no packed textures is recorded honestly as not_assessable
            blend_entry = next(i for i in imgs if i["parent_original_path"] == "project/scene.blend")
            assert blend_entry["assessable"] is False
            assert blend_entry["search_job"]["search_status"] == ImageSearchStatus.NOT_ASSESSABLE.value
    finally:
        app.dependency_overrides.clear()
        engine.dispose()
