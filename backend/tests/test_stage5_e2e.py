import hashlib
import io
import json
from pathlib import Path
from unittest.mock import patch
import zipfile

from fastapi.testclient import TestClient
import numpy as np
from PIL import Image, PngImagePlugin
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.core.config import Settings
from app.core.storage import StorageManager, get_storage_manager
from app.database.base import Base
from app.database.session import get_db
from app.main import app
from app.models.stage5 import AIAssessmentRun, AssessmentStatus, Stage5Run, Stage5RunStatus
from app.models.submission import FileOperation
from app.processing.ai_assessment.models import NOT_ASSESSABLE_MESSAGE, RED_FLAG_WARNING
from app.processing.ai_assessment.orchestrator import Stage5Processor
from app.processing.stage1.processor import Stage1Processor
from app.processing.stage2.processor import Stage2Processor
from app.rules.registry import get_rules_registry


def _make_textured_png_bytes(seed: int = 1, *, with_sd_params: bool = False) -> bytes:
    rng = np.random.default_rng(seed)
    h, w = 224, 224
    y = np.linspace(0, 1, h)[:, None]
    x = np.linspace(0, 1, w)[None, :]
    r = 120 + 60 * np.sin(3 * x) + rng.normal(0, 14, (h, w))
    g = 110 + 50 * np.cos(2 * y) + rng.normal(0, 14, (h, w))
    b = 130 + 40 * np.sin(2 * x + y) + rng.normal(0, 14, (h, w))
    arr = np.clip(np.stack([r, g, b], axis=-1), 0, 255).astype(np.uint8)
    img = Image.fromarray(arr, mode="RGB")
    buf = io.BytesIO()
    if with_sd_params:
        info = PngImagePlugin.PngInfo()
        info.add_text(
            "parameters",
            "futuristic poster\nSteps: 28, Sampler: Euler a, CFG scale: 7, Seed: 998877",
        )
        img.save(buf, format="PNG", pnginfo=info)
    else:
        img.save(buf, format="PNG")
    return buf.getvalue()


def _zip_bytes(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


def _setup_pipeline_env(tmp_path: Path):
    db_path = tmp_path / "e2e_stage5.db"
    engine = create_engine(
        f"sqlite:///{db_path}",
        connect_args={"check_same_thread": False},
        future=True,
    )
    Base.metadata.create_all(bind=engine)
    TestSession = sessionmaker(bind=engine, autocommit=False, autoflush=False, expire_on_commit=False)

    storage = StorageManager(tmp_path / "storage")
    storage.ensure_directories()
    settings = Settings(
        iit_code="47",
        iit_code_status="confirmed",
        reverse_image_search_provider="none",
        ai_assessment_external_enabled=False,
    )

    def override_get_db():
        db = TestSession()
        try:
            yield db
        finally:
            db.close()

    def run_all_stages(submission_id: str) -> str:
        db = TestSession()
        try:
            s1 = Stage1Processor(
                storage=storage,
                rules_registry=get_rules_registry(),
                settings=settings,
            )
            sub = s1.process_submission(db, submission_id)
            if sub.status in ("completed", "completed_with_warnings"):
                s2 = Stage2Processor(storage=storage, settings=settings)
                s2_run = s2.process_submission(db, submission_id, job_id=f"s2_{submission_id}")
                if s2_run.status in ("completed", "completed_with_warnings"):
                    s5 = Stage5Processor(storage=storage, settings=settings)
                    s5.process_submission(db, submission_id, job_id=f"s5_{submission_id}")
        finally:
            db.close()
        return f"job_{submission_id}"

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_storage_manager] = lambda: storage
    return TestClient(app), TestSession, storage, settings, run_all_stages


def test_stage5_full_pipeline_partial_failures_report_immutability_and_rerun(tmp_path: Path) -> None:
    client, TestSession, storage, settings, run_all = _setup_pipeline_env(tmp_path)
    try:
        # Check engine registry & health endpoints first
        eng_resp = client.get("/api/v1/ai-assessment/engines")
        assert eng_resp.status_code == 200
        eng_data = eng_resp.json()
        assert len(eng_data["engines"]) == 6
        assert eng_data["external_services_enabled"] is False
        assert eng_data["red_flag_threshold"] == 70.0

        health_resp = client.get("/api/v1/ai-assessment/health")
        assert health_resp.status_code == 200
        assert health_resp.json()["status"] == "healthy"
        assert health_resp.json()["external_services_enabled"] is False

        # Build a mixed submission testing partial failures, red flag, clean image, code, and unsupported 3D
        zip_payload = _zip_bytes(
            {
                "clean_render.png": _make_textured_png_bytes(seed=10, with_sd_params=False),
                "ai_generated_asset.png": _make_textured_png_bytes(seed=20, with_sd_params=True),
                "corrupted_image.jpg": b"\xff\xd8\xffCORRUPTED_BYTES",
                "sculpt_source.zpr": b"\x00\x01\x02ZBRUSH_UNSUPPORTED_BINARY\xff\xfe\x00\x80",
                "pipeline_helper.py": b"def main():\n    return 42\n",
            }
        )
        orig_zip_sha = hashlib.sha256(zip_payload).hexdigest()

        with patch("app.api.routes.submissions.enqueue_stage1_job", side_effect=run_all):
            upload_resp = client.post(
                "/api/v1/submissions",
                data={"competition_id": "photoshop_battle"},
                files={"files": ("mixed_submission.zip", zip_payload, "application/zip")},
            )
        assert upload_resp.status_code == 201
        sub_id = upload_resp.json()["submission"]["id"]

        # Verify Stage 1 and Stage 2 still succeeded and preserved their manifests!
        assert client.get(f"/api/v1/submissions/{sub_id}/stage1").status_code == 200
        assert client.get(f"/api/v1/submissions/{sub_id}/stage2").status_code == 200
        reports_dir = storage.submission_reports_dir(sub_id)
        assert (reports_dir / "stage1_processing_manifest.json").is_file()
        assert (reports_dir / "stage2_processing_manifest.json").is_file()
        assert (reports_dir / "stage5_ai_assessment_report.json").is_file()

        # Verify Stage 5 summary & progress endpoints
        s5_summary = client.get(f"/api/v1/submissions/{sub_id}/stage5")
        assert s5_summary.status_code == 200
        s5_data = s5_summary.json()
        assert s5_data["stage5_status"] in (
            Stage5RunStatus.COMPLETED.value,
            Stage5RunStatus.COMPLETED_WITH_WARNINGS.value,
        )
        assert s5_data["counts"]["total_files"] == 5
        assert s5_data["counts"]["assessed_files"] == 2
        assert s5_data["counts"]["red_flag_files"] == 1
        assert s5_data["counts"]["not_assessable_files"] == 1
        assert s5_data["counts"]["failed_files"] == 1
        assert s5_data["counts"]["insufficient_evidence_files"] == 1
        assert s5_data["report_ready"] is True

        s5_prog = client.get(f"/api/v1/submissions/{sub_id}/stage5/progress")
        assert s5_prog.status_code == 200
        assert s5_prog.json()["percentage_completion"] == 100.0

        # Verify paginated per-file results
        files_resp = client.get(f"/api/v1/submissions/{sub_id}/stage5/files")
        assert files_resp.status_code == 200
        items = files_resp.json()["items"]
        assert len(items) == 5

        by_substr = {
            key: next(it for it in items if key in it["filename"])
            for key in ("ai_generated_asset", "clean_render", "corrupted_image", "sculpt_source", "pipeline_helper")
        }
        assert by_substr["ai_generated_asset"]["red_flag"] is True
        assert by_substr["ai_generated_asset"]["red_flag_warning"] == RED_FLAG_WARNING
        assert by_substr["clean_render"]["assessment_status"] == AssessmentStatus.ASSESSED.value
        assert by_substr["clean_render"]["red_flag"] is False
        assert by_substr["corrupted_image"]["assessment_status"] == AssessmentStatus.ASSESSMENT_FAILED.value
        assert by_substr["corrupted_image"]["overall_score"] is None
        assert by_substr["sculpt_source"]["assessment_status"] == AssessmentStatus.NOT_ASSESSABLE.value
        assert by_substr["sculpt_source"]["summary_message"] == NOT_ASSESSABLE_MESSAGE
        assert by_substr["pipeline_helper"]["assessment_status"] == AssessmentStatus.INSUFFICIENT_EVIDENCE.value
        assert by_substr["pipeline_helper"]["overall_score"] is None

        # Verify detailed file endpoint & audit trail
        ai_file_id = by_substr["ai_generated_asset"]["file_id"]
        detail_resp = client.get(f"/api/v1/submissions/{sub_id}/stage5/files/{ai_file_id}")
        assert detail_resp.status_code == 200
        detail_data = detail_resp.json()
        assert len(detail_data["metrics"]) >= 4
        assert len(detail_data["evidence"]) >= 1
        assert len(detail_data["stage5_operations"]) == 1

        # Verify Stage 5 report endpoint (JSON & download)
        rep_resp = client.get(f"/api/v1/submissions/{sub_id}/stage5/report")
        assert rep_resp.status_code == 200
        report = rep_resp.json()
        assert report["submission"]["submission_id"] == sub_id
        assert len(report["high_risk_files"]) == 1
        assert len(report["unsupported_files"]) == 1
        assert len(report["failed_assessments"]) == 1
        assert "human_review_disclaimer" in report

        dl_resp = client.get(f"/api/v1/submissions/{sub_id}/stage5/report?download=true")
        assert dl_resp.status_code == 200
        assert "attachment" in dl_resp.headers.get("content-disposition", "").lower()
        assert json.loads(dl_resp.content)["submission"]["submission_id"] == sub_id

        # Verify idempotent rerun works without duplicating latest-run per-file results
        def sync_stage5_only(sid: str) -> str:
            db = TestSession()
            try:
                Stage5Processor(storage=storage, settings=settings).process_submission(db, sid, job_id="s5_rerun")
            finally:
                db.close()
            return "s5_rerun"

        with patch("app.api.routes.stage5.enqueue_stage5_submission_job", side_effect=sync_stage5_only):
            rerun_resp = client.post(f"/api/v1/submissions/{sub_id}/stage5/run")
        assert rerun_resp.status_code == 202
        s5_after = client.get(f"/api/v1/submissions/{sub_id}/stage5").json()
        assert s5_after["run"]["run_number"] == 2
        assert len(client.get(f"/api/v1/submissions/{sub_id}/stage5/files").json()["items"]) == 5

        # Verify original upload remains 100% immutable!
        orig_zip_files = list(storage.submission_original_dir(sub_id).glob("*.zip"))
        assert len(orig_zip_files) == 1
        assert hashlib.sha256(orig_zip_files[0].read_bytes()).hexdigest() == orig_zip_sha

        # Verify DB audit operations recorded for stage5
        db = TestSession()
        try:
            ops = list(
                db.scalars(
                    select(FileOperation).where(
                        FileOperation.submission_id == sub_id,
                        FileOperation.stage == "stage5",
                    )
                ).all()
            )
            assert len(ops) == 10  # 5 files × 2 runs (append-only audit trail!)
        finally:
            db.close()
    finally:
        app.dependency_overrides.clear()


def test_stage5_cannot_start_before_stage2_completes(tmp_path: Path) -> None:
    client, TestSession, storage, settings, _run_all = _setup_pipeline_env(tmp_path)
    try:
        def stage1_only(sid: str) -> str:
            db = TestSession()
            try:
                Stage1Processor(
                    storage=storage,
                    rules_registry=get_rules_registry(),
                    settings=settings,
                ).process_submission(db, sid)
            finally:
                db.close()
            return "s1_only"

        zip_payload = _zip_bytes({"img.png": _make_textured_png_bytes(seed=1)})
        with patch("app.api.routes.submissions.enqueue_stage1_job", side_effect=stage1_only):
            resp = client.post(
                "/api/v1/submissions",
                data={"competition_id": "photoshop_battle"},
                files={"files": ("only_s1.zip", zip_payload, "application/zip")},
            )
        assert resp.status_code == 201
        sub_id = resp.json()["submission"]["id"]

        # Triggering Stage 5 before Stage 2 runs must return 409 stage5_not_ready!
        s5_try = client.post(f"/api/v1/submissions/{sub_id}/stage5/run")
        assert s5_try.status_code == 409
        assert s5_try.json()["error_code"] == "stage5_not_ready"
    finally:
        app.dependency_overrides.clear()
