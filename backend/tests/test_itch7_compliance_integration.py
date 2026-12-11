import io
import json
from pathlib import Path
import shutil
import subprocess
from unittest.mock import patch
import zipfile

from fastapi.testclient import TestClient
import numpy as np
from PIL import Image
from pypdf import PdfReader
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.core.config import Settings
from app.core.storage import StorageManager, get_storage_manager
from app.database.base import Base
from app.database.session import get_db
from app.main import app
from app.models.compliance import ComplianceEvaluationRun, HumanReview
from app.processing.ai_assessment.orchestrator import Stage5Processor
from app.processing.compliance.evaluator import ComplianceEvaluator
from app.processing.stage1.processor import Stage1Processor
from app.processing.stage2.processor import Stage2Processor
from app.rules.registry import get_rules_registry


def _make_distinct_png(seed: int, size: tuple[int, int] = (160, 160)) -> bytes:
    rng = np.random.default_rng(seed)
    h, w = size
    y = np.linspace(0, 1, h)[:, None]
    x = np.linspace(0, 1, w)[None, :]
    r = 128 + 90 * np.sin((seed + 1) * x + y) + rng.normal(0, 10, (h, w))
    g = 128 + 90 * np.cos((seed + 2) * y - x) + rng.normal(0, 10, (h, w))
    b = 128 + 90 * np.sin((seed + 3) * (x + y)) + rng.normal(0, 10, (h, w))
    arr = np.clip(np.stack([r, g, b], axis=-1), 0, 255).astype(np.uint8)
    img = Image.fromarray(arr, mode="RGB")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_visually_similar_variant(png_bytes: bytes) -> bytes:
    """Re-encode PNG with a tiny brightness tweak so SHA-256 differs but dHash stays near-identical."""
    img = Image.open(io.BytesIO(png_bytes)).convert("RGB")
    arr = np.asarray(img, dtype=np.int16)
    arr = np.clip(arr + 2, 0, 255).astype(np.uint8)
    out = Image.fromarray(arr, mode="RGB")
    buf = io.BytesIO()
    out.save(buf, format="JPEG", quality=92)
    return buf.getvalue()


def _make_zip(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for k, v in entries.items():
            zf.writestr(k, v)
    return buf.getvalue()


def _make_minimal_mp4(tmp_path: Path, name: str, duration: float = 2.0) -> bytes | None:
    if shutil.which("ffmpeg") is None:
        return None
    out_path = tmp_path / name
    proc = subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"testsrc=duration={duration}:size=160x90:rate=10",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(out_path),
        ],
        capture_output=True,
        timeout=30,
        check=False,
    )
    if proc.returncode != 0 or not out_path.is_file():
        return None
    return out_path.read_bytes()


def _setup_pipeline_client(tmp_path: Path):
    db_path = tmp_path / "itch7_compliance.db"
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
        temporary_iit_code="37",
        iit_code_status="confirmed",
        temporary_iit_code_competitions="design_marathon",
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
                storage=storage, rules_registry=get_rules_registry(), settings=settings
            )
            sub = s1.process_submission(db, submission_id)
            if sub.status in ("completed", "completed_with_warnings"):
                s2 = Stage2Processor(storage=storage, settings=settings)
                s2_run = s2.process_submission(db, submission_id, job_id=f"s2_{submission_id}")
                if s2_run.status in ("completed", "completed_with_warnings"):
                    s5 = Stage5Processor(storage=storage, settings=settings)
                    s5.process_submission(db, submission_id, job_id=f"s5_{submission_id}")
                    ev = ComplianceEvaluator(
                        storage=storage, rules_registry=get_rules_registry(), settings=settings
                    )
                    ev.evaluate_submission(db, submission_id, job_id=f"cmp_{submission_id}")
        finally:
            db.close()
        return f"job_{submission_id}"

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_storage_manager] = lambda: storage
    return TestClient(app), TestSession, storage, run_all_stages


def test_portal_timestamps_compliance_rerun_and_report_provenance(tmp_path: Path):
    client, SessionCls, _, run_all_stages = _setup_pipeline_client(tmp_path)
    try:
        zip_data = _make_zip(
            {
                "47_OGD_poster.jpg": _make_visually_similar_variant(_make_distinct_png(1)),
                "screenshots/day1.jpg": _make_visually_similar_variant(_make_distinct_png(2)),
            }
        )
        with patch("app.api.routes.submissions.enqueue_stage1_job", side_effect=run_all_stages):
            up = client.post(
                "/api/v1/submissions",
                data={"competition_id": "graphic_design_competition"},
                files={"files": ("47_OGD_entry.zip", zip_data, "application/zip")},
            )
        assert up.status_code == 201, up.text
        sub_id = up.json()["submission"]["id"]

        # Record a human review on Run #1 to ensure reruns preserve Run #1 & prior reviews!
        rev1 = client.post(
            f"/api/v1/submissions/{sub_id}/compliance/reviews",
            json={
                "rule_id": "graphic_design_competition.daily_screenshots",
                "reviewer_decision": "needs_additional_information",
                "reviewer_note": "Waiting for Google Form export",
            },
        )
        assert rev1.status_code == 201

        # Import official portal submission timestamp AFTER Dec 24, 2026 11:59 PM IST (20 min late!)
        csv_late = (
            "submission_id,competition_id,official_submission_timestamp,source_platform\n"
            f"{sub_id},graphic_design_competition,2026-12-25T00:19:00+05:30,Official Competition Portal\n"
        ).encode("utf-8")
        imp = client.post(
            "/api/v1/evidence/imports/timestamps",
            files={"file": ("ogd_portal_late.csv", csv_late, "text/csv")},
            data={
                "evidence_category": "portal_submission_timestamps",
                "competition_id": "graphic_design_competition",
            },
        )
        assert imp.status_code == 201, imp.text
        ev_id = imp.json()["evidence"]["id"]

        # Rerun BEFORE verification -> unverified timestamp MUST NOT become a confirmed VIOLATION!
        rerun_unver = client.post(
            f"/api/v1/submissions/{sub_id}/compliance/rerun?sync=true"
        )
        assert rerun_unver.status_code == 202, rerun_unver.text
        assert rerun_unver.json()["run_number"] == 2

        late_rule_unver = client.get(
            f"/api/v1/submissions/{sub_id}/compliance/rules/graphic_design_competition.late_submission_penalties"
        )
        assert late_rule_unver.status_code == 200
        assert late_rule_unver.json()["rule_evaluation"]["compliance_status"] == "manual_review"
        assert late_rule_unver.json()["rule_evaluation"]["used_organizer_evidence"] is True

        # Now explicitly verify the official portal timestamp!
        ver = client.post(
            f"/api/v1/evidence/{ev_id}/verify",
            json={
                "verification_status": "verified",
                "evaluator_notes": "Confirmed against official Unstop/portal log export.",
            },
        )
        assert ver.status_code == 200

        # Trigger controlled compliance rerun #3
        rerun_ver = client.post(
            f"/api/v1/submissions/{sub_id}/compliance/rerun?sync=true"
        )
        assert rerun_ver.status_code == 202
        assert rerun_ver.json()["run_number"] == 3

        late_rule_ver = client.get(
            f"/api/v1/submissions/{sub_id}/compliance/rules/graphic_design_competition.late_submission_penalties"
        )
        assert late_rule_ver.status_code == 200
        r_body = late_rule_ver.json()
        assert r_body["rule_evaluation"]["compliance_status"] == "violation"
        assert r_body["rule_evaluation"]["used_organizer_evidence"] is True
        org_ev = next(e for e in r_body["evidence"] if e["source_stage"] == "organizer_evidence")
        assert org_ev["technical_details"]["official_portal_timestamp_raw"] == "2026-12-25T00:19:00+05:30"
        assert org_ev["technical_details"]["original_timezone"] == "+05:30"
        assert org_ev["technical_details"]["evidence_imported_at"] is not None
        assert org_ev["technical_details"]["validator_uploaded_at_utc"] is not None

        # Verify append-only runs & prior human reviews were NOT overwritten or deleted
        db = SessionCls()
        try:
            runs = list(
                db.scalars(
                    select(ComplianceEvaluationRun).where(
                        ComplianceEvaluationRun.submission_id == sub_id
                    )
                ).all()
            )
            assert len(runs) == 3
            revs = list(
                db.scalars(
                    select(HumanReview).where(HumanReview.submission_id == sub_id)
                ).all()
            )
            assert len(revs) == 1
        finally:
            db.close()

        # Inspect updated JSON & PDF reports for organizer evidence provenance & no path leakage
        json_rep = client.get(f"/api/v1/submissions/{sub_id}/compliance/report?format=json")
        assert json_rep.status_code == 200
        jdata = json_rep.json()
        assert str(tmp_path) not in json_rep.text
        org_prov = jdata["organizer_evidence_provenance"]
        assert org_prov["verified_evidence_count"] == 1
        assert any(
            f["rule_id"] == "graphic_design_competition.late_submission_penalties"
            for f in org_prov["findings_using_organizer_evidence"]
        )

        pdf_rep = client.get(f"/api/v1/submissions/{sub_id}/compliance/report?format=pdf")
        assert pdf_rep.status_code == 200
        reader = PdfReader(io.BytesIO(pdf_rep.content))
        pdf_text = "\n".join(p.extract_text() or "" for p in reader.pages)
        assert "Organizer-Provided Evidence" in pdf_text
        assert ev_id in pdf_text
        assert str(tmp_path) not in pdf_text
    finally:
        app.dependency_overrides.clear()


def test_photoshop_battle_stock_pack_exact_vs_visual_similarity(tmp_path: Path):
    client, _, _, run_all_stages = _setup_pipeline_client(tmp_path)
    try:
        # Build official stock pack of 15 images
        stock_imgs = {f"stock_{i:02d}.png": _make_distinct_png(100 + i) for i in range(1, 16)}
        pack_zip = _make_zip(stock_imgs)

        # Build submission containing 6 EXACT stock images + 1 visually similar re-encoded image
        sub_entries = {
            f"raw/stock_{i:02d}.png": stock_imgs[f"stock_{i:02d}.png"] for i in range(1, 7)
        }
        sub_entries["47_PSB_final.jpg"] = _make_visually_similar_variant(stock_imgs["stock_07.png"])
        sub_zip = _make_zip(sub_entries)

        with patch("app.api.routes.submissions.enqueue_stage1_job", side_effect=run_all_stages):
            up = client.post(
                "/api/v1/submissions",
                data={"competition_id": "photoshop_battle"},
                files={"files": ("47_PSB_entry.zip", sub_zip, "application/zip")},
            )
        assert up.status_code == 201
        sub_id = up.json()["submission"]["id"]

        # Upload official stock pack (starts unverified -> pending)
        pack_res = client.post(
            "/api/v1/evidence/upload",
            files={"file": ("psb_official_stock_15.zip", pack_zip, "application/zip")},
            data={
                "evidence_category": "official_stock_pack",
                "competition_id": "photoshop_battle",
                "source_platform": "Official Event Pack",
            },
        )
        assert pack_res.status_code == 201, pack_res.text
        pack_id = pack_res.json()["evidence"]["id"]
        assert pack_res.json()["evidence"]["asset_files_count"] == 15

        # Check asset inventory endpoint separates exact SHA-256 matches from visual similarity
        inv = client.get(
            "/api/v1/evidence/assets",
            params={"competition_id": "photoshop_battle", "submission_id": sub_id},
        )
        assert inv.status_code == 200
        matches = inv.json()["submission_matches"]
        assert matches["distinct_exact_sha256_count"] == 6
        assert matches["distinct_verified_exact_sha256_count"] == 0  # pack not yet verified!
        assert matches["distinct_visual_similarity_count"] >= 1

        # Before verifying pack -> stock_image_usage MUST remain manual_review!
        client.post(f"/api/v1/submissions/{sub_id}/compliance/rerun?sync=true")
        r_unver = client.get(
            f"/api/v1/submissions/{sub_id}/compliance/rules/photoshop_battle.stock_image_usage"
        )
        assert r_unver.json()["rule_evaluation"]["compliance_status"] == "manual_review"

        # Verify stock pack -> rerun -> >=6 exact SHA-256 matches confirmed -> COMPLIANT!
        client.post(
            f"/api/v1/evidence/{pack_id}/verify",
            json={"verification_status": "verified", "evaluator_notes": "Official 15-image stock pack."},
        )
        client.post(f"/api/v1/submissions/{sub_id}/compliance/rerun?sync=true")
        r_ver = client.get(
            f"/api/v1/submissions/{sub_id}/compliance/rules/photoshop_battle.stock_image_usage"
        )
        assert r_ver.json()["rule_evaluation"]["compliance_status"] == "compliant"
        assert r_ver.json()["rule_evaluation"]["used_organizer_evidence"] is True
    finally:
        app.dependency_overrides.clear()


def test_alpha_map_proof_not_auto_valid_and_base_animation_comparison(tmp_path: Path):
    client, _, _, run_all_stages = _setup_pipeline_client(tmp_path)
    try:
        # 1. 3D Sculpting alpha-map proof: upload alone MUST NOT mark compliant!
        sculpt_zip = _make_zip({"47_3DS_render_front.png": _make_distinct_png(50)})
        with patch("app.api.routes.submissions.enqueue_stage1_job", side_effect=run_all_stages):
            up_s = client.post(
                "/api/v1/submissions",
                data={"competition_id": "3d_sculpting_battle"},
                files={"files": ("47_3DS_entry.zip", sculpt_zip, "application/zip")},
            )
        sub_3ds = up_s.json()["submission"]["id"]

        ap = client.post(
            "/api/v1/evidence/upload",
            files={"file": ("alpha_proof.png", _make_distinct_png(51), "image/png")},
            data={
                "evidence_category": "alpha_map_proof",
                "competition_id": "3d_sculpting_battle",
                "submission_id": sub_3ds,
                "source_platform": "Google Form",
            },
        )
        assert ap.status_code == 201
        ap_id = ap.json()["evidence"]["id"]

        client.post(f"/api/v1/submissions/{sub_3ds}/compliance/rerun?sync=true")
        r_pending = client.get(
            f"/api/v1/submissions/{sub_3ds}/compliance/rules/3d_sculpting_battle.alpha_map_video_proof"
        )
        assert r_pending.json()["rule_evaluation"]["compliance_status"] == "manual_review"

        # After explicit evaluator verification -> compliant!
        client.post(
            f"/api/v1/evidence/{ap_id}/verify",
            json={"verification_status": "verified", "evaluator_notes": "Confirmed Blender proof 1 day prior."},
        )
        client.post(f"/api/v1/submissions/{sub_3ds}/compliance/rerun?sync=true")
        r_ok = client.get(
            f"/api/v1/submissions/{sub_3ds}/compliance/rules/3d_sculpting_battle.alpha_map_video_proof"
        )
        assert r_ok.json()["rule_evaluation"]["compliance_status"] == "compliant"

        # 2. Online 3D Animation official base animation + comparison workspace
        base_mp4 = _make_minimal_mp4(tmp_path, "base_anim.mp4", duration=2.0)
        sub_mp4 = _make_minimal_mp4(tmp_path, "submitted_anim.mp4", duration=2.0)
        if base_mp4 and sub_mp4:
            anim_zip = _make_zip({"47_O3DA_final.mp4": sub_mp4})
            with patch("app.api.routes.submissions.enqueue_stage1_job", side_effect=run_all_stages):
                up_a = client.post(
                    "/api/v1/submissions",
                    data={"competition_id": "3d_animation_competition"},
                    files={"files": ("47_O3DA_entry.zip", anim_zip, "application/zip")},
                )
            sub_anim = up_a.json()["submission"]["id"]

            ba = client.post(
                "/api/v1/evidence/upload",
                files={"file": ("official_base_2026.mp4", base_mp4, "video/mp4")},
                data={
                    "evidence_category": "official_base_animation",
                    "competition_id": "3d_animation_competition",
                    "source_platform": "Organizers",
                },
            )
            assert ba.status_code == 201, ba.text
            ba_id = ba.json()["evidence"]["id"]
            assert ba.json()["evidence"]["metadata"]["video_inspection"]["inspected"] is True

            # Verify base animation and fetch comparison workspace
            client.post(
                f"/api/v1/evidence/{ba_id}/verify",
                json={"verification_status": "verified"},
            )
            comp_res = client.get(
                "/api/v1/evidence/base-animations",
                params={"competition_id": "3d_animation_competition", "submission_id": sub_anim},
            )
            assert comp_res.status_code == 200
            comp_item = comp_res.json()["items"][0]
            assert comp_item["factual_comparison"]["camera_fidelity_verified"] is False
            assert comp_item["factual_comparison"]["motion_fidelity_verified"] is False
            assert comp_item["factual_comparison"]["resolution_matches"] is True

            # Compliance rerun: base_animation_retention MUST remain manual_review!
            client.post(f"/api/v1/submissions/{sub_anim}/compliance/rerun?sync=true")
            r_ret = client.get(
                f"/api/v1/submissions/{sub_anim}/compliance/rules/3d_animation_competition.base_animation_retention"
            )
            assert r_ret.json()["rule_evaluation"]["compliance_status"] == "manual_review"
            assert r_ret.json()["rule_evaluation"]["used_organizer_evidence"] is True
    finally:
        app.dependency_overrides.clear()


def test_screenshot_timestamps_preserve_ambiguities_and_manual_evidence_links_rules(tmp_path: Path):
    client, _, _, run_all_stages = _setup_pipeline_client(tmp_path)
    try:
        sub_zip = _make_zip(
            {
                "47_PSB_final.jpg": _make_visually_similar_variant(_make_distinct_png(77)),
                "screenshots/shot_1.png": _make_distinct_png(78),
                "screenshots/shot_2.png": _make_distinct_png(79),
            }
        )
        with patch("app.api.routes.submissions.enqueue_stage1_job", side_effect=run_all_stages):
            up = client.post(
                "/api/v1/submissions",
                data={"competition_id": "photoshop_battle"},
                files={"files": ("47_PSB_shots.zip", sub_zip, "application/zip")},
            )
        sub_id = up.json()["submission"]["id"]

        # Without organizer evidence, screenshot_cadence & missing_screenshot_penalties MUST NOT be confirmed violations!
        cad_before = client.get(
            f"/api/v1/submissions/{sub_id}/compliance/rules/photoshop_battle.screenshot_cadence"
        )
        assert cad_before.json()["rule_evaluation"]["compliance_status"] == "not_verifiable"
        miss_before = client.get(
            f"/api/v1/submissions/{sub_id}/compliance/rules/photoshop_battle.missing_screenshot_penalties"
        )
        assert miss_before.json()["rule_evaluation"]["compliance_status"] == "not_verifiable"

        # Import screenshot timestamps with a 50-minute gap (exceeds 30-min cadence)
        csv_shots = (
            "submission_id,competition_id,screenshot_filename,official_timestamp,source_platform\n"
            f"{sub_id},photoshop_battle,shot_1.png,2026-12-20T10:30:00+05:30,Google Forms\n"
            f"{sub_id},photoshop_battle,shot_2.png,2026-12-20T11:20:00+05:30,Google Forms\n"
        ).encode("utf-8")
        imp = client.post(
            "/api/v1/evidence/imports/timestamps",
            files={"file": ("psb_shots_gap.csv", csv_shots, "text/csv")},
            data={
                "evidence_category": "screenshot_timestamps",
                "competition_id": "photoshop_battle",
            },
        )
        assert imp.status_code == 201
        ev_id = imp.json()["evidence"]["id"]
        client.post(
            f"/api/v1/evidence/{ev_id}/verify",
            json={"verification_status": "verified", "evaluator_notes": "Verified Google Form log."},
        )

        # Also upload manual evaluator evidence tagged for photoshop_battle.stock_image_usage
        man = client.post(
            "/api/v1/evidence/upload",
            files={"file": ("judge_note.txt", b"Evaluator manual verification note", "text/plain")},
            data={
                "evidence_category": "manual_evaluator_evidence",
                "competition_id": "photoshop_battle",
                "submission_id": sub_id,
                "target_rule_ids": "photoshop_battle.stock_image_usage",
                "evaluator_notes": "Attached manual confirmation memo",
            },
        )
        assert man.status_code == 201

        client.post(f"/api/v1/submissions/{sub_id}/compliance/rerun?sync=true")

        # Cadence gap -> potential_violation (NOT auto-confirmed violation), with organizer evidence!
        cad_after = client.get(
            f"/api/v1/submissions/{sub_id}/compliance/rules/photoshop_battle.screenshot_cadence"
        )
        assert cad_after.json()["rule_evaluation"]["compliance_status"] == "potential_violation"
        assert cad_after.json()["rule_evaluation"]["used_organizer_evidence"] is True

        # Ambiguous screenshot_delay_penalty MUST stay manual_review!
        delay_after = client.get(
            f"/api/v1/submissions/{sub_id}/compliance/rules/photoshop_battle.screenshot_delay_penalty"
        )
        assert delay_after.json()["rule_evaluation"]["compliance_status"] == "manual_review"
        assert delay_after.json()["rule_evaluation"]["is_ambiguous"] is True
        assert delay_after.json()["rule_evaluation"]["used_organizer_evidence"] is True

        # Manual evaluator evidence attached to target rule
        stock_after = client.get(
            f"/api/v1/submissions/{sub_id}/compliance/rules/photoshop_battle.stock_image_usage"
        )
        assert stock_after.json()["rule_evaluation"]["used_organizer_evidence"] is True
    finally:
        app.dependency_overrides.clear()
