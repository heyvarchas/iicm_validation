import io
import json
from pathlib import Path
from unittest.mock import patch
import zipfile

from fastapi.testclient import TestClient
import numpy as np
from PIL import Image, PngImagePlugin
from pypdf import PdfReader
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.config import Settings
from app.core.storage import StorageManager, get_storage_manager
from app.database.base import Base
from app.database.session import get_db
from app.main import app
from app.processing.ai_assessment.orchestrator import Stage5Processor
from app.processing.compliance.base import MANDATORY_REPORT_DISCLAIMER
from app.processing.compliance.evaluator import ComplianceEvaluator
from app.processing.stage1.processor import Stage1Processor
from app.processing.stage2.processor import Stage2Processor
from app.rules.registry import get_rules_registry


def _make_png_bytes(seed: int = 1, *, with_sd_params: bool = False) -> bytes:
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
            "cyberpunk poster\nSteps: 30, Sampler: Euler a, CFG scale: 7, Seed: 424242",
        )
        img.save(buf, format="PNG", pnginfo=info)
    else:
        img.save(buf, format="PNG")
    return buf.getvalue()


def _make_minimal_psd_bytes() -> bytes:
    # Minimal valid 8BPS v1 header (26 bytes) + empty color/resources/layers/compression
    import struct

    header = b"8BPS" + struct.pack(">HHIHIIHH", 1, 0, 0, 3, 64, 64, 8, 3)
    return header + struct.pack(">IIIH", 0, 0, 0, 0) + (b"\x80" * (64 * 64 * 3))


def _zip_bytes(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


def _setup_full_pipeline_client(tmp_path: Path):
    db_path = tmp_path / "e2e_compliance.db"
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

    def run_full_pipeline(submission_id: str) -> str:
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
                    ev = ComplianceEvaluator(
                        storage=storage,
                        rules_registry=get_rules_registry(),
                        settings=settings,
                    )
                    ev.evaluate_submission(db, submission_id, job_id=f"cmp_{submission_id}")
        finally:
            db.close()
        return f"job_{submission_id}"

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_storage_manager] = lambda: storage
    return TestClient(app), TestSession, storage, settings, run_full_pipeline


def test_full_e2e_pipeline_reports_reviews_and_traceability(tmp_path: Path) -> None:
    client, TestSession, storage, settings, run_all = _setup_full_pipeline_client(tmp_path)
    try:
        # 1. Health endpoint
        health = client.get("/api/v1/compliance/health")
        assert health.status_code == 200
        hdata = health.json()
        assert hdata["status"] == "healthy"
        assert hdata["rules_registry_healthy"] is True
        assert hdata["loaded_competitions"] == 5
        assert hdata["total_rules"] == 86
        assert hdata["pdf_generator_available"] is True

        # 2. Upload realistic Online Graphic Design submission
        zip_payload = _zip_bytes(
            {
                "final_poster.jpeg": _make_png_bytes(seed=7, with_sd_params=True),
                "description.txt": b"Concept write-up describing our graphic design entry.\n",
                "raw/design_source.psd": _make_minimal_psd_bytes(),
                "raw/stage_1.png": _make_png_bytes(seed=11),
                "raw/stage_2.png": _make_png_bytes(seed=12),
                "raw/stage_3.png": _make_png_bytes(seed=13),
            }
        )
        with patch("app.api.routes.submissions.enqueue_stage1_job", side_effect=run_all):
            resp = client.post(
                "/api/v1/submissions",
                data={"competition_id": "graphic_design_competition"},
                files={"files": ("ogd_entry.zip", zip_payload, "application/zip")},
            )
        assert resp.status_code == 201
        sub_id = resp.json()["submission"]["id"]

        # 3. Verify Stage 1, Stage 2, Stage 5, AND Compliance summaries all exist
        assert client.get(f"/api/v1/submissions/{sub_id}/stage1").status_code == 200
        assert client.get(f"/api/v1/submissions/{sub_id}/stage2").status_code == 200
        assert client.get(f"/api/v1/submissions/{sub_id}/stage5").status_code == 200

        comp_resp = client.get(f"/api/v1/submissions/{sub_id}/compliance")
        assert comp_resp.status_code == 200
        cdata = comp_resp.json()
        assert cdata["submission_id"] == sub_id
        assert cdata["competition_id"] == "graphic_design_competition"
        assert cdata["json_report_ready"] is True
        assert cdata["pdf_report_ready"] is True
        assert cdata["counts"]["total_rules_in_competition"] == 10
        assert cdata["mandatory_disclaimer"] == MANDATORY_REPORT_DISCLAIMER
        # Never expose internal filesystem paths!
        assert str(tmp_path) not in json.dumps(cdata)

        # 4. Progress endpoint
        prog = client.get(f"/api/v1/submissions/{sub_id}/compliance/progress")
        assert prog.status_code == 200
        assert prog.json()["percentage_completion"] == 100.0

        # 5. Paginated & filtered rules list
        rules_all = client.get(f"/api/v1/submissions/{sub_id}/compliance/rules?page=1&page_size=50")
        assert rules_all.status_code == 200
        rdata = rules_all.json()
        assert rdata["total"] == 10
        assert len(rdata["items"]) == 10

        filtered = client.get(
            f"/api/v1/submissions/{sub_id}/compliance/rules?category=ai_policy&requires_human_review=true"
        )
        assert filtered.status_code == 200
        assert filtered.json()["total"] == 1
        ai_rule = filtered.json()["items"][0]
        assert ai_rule["rule_id"] == "graphic_design_competition.ai_prohibition"
        assert ai_rule["compliance_status"] != "violation"  # AI indicator is NEVER a confirmed violation!

        # 6. Single rule detail & evidence traceability
        detail = client.get(
            f"/api/v1/submissions/{sub_id}/compliance/rules/graphic_design_competition.ai_prohibition"
        )
        assert detail.status_code == 200
        ddata = detail.json()
        assert ddata["rule_evaluation"]["rulebook_page"] == 5
        assert len(ddata["evidence"]) >= 1

        # 7. Human review workflow (append-only & preserves automated finding!)
        post_rev = client.post(
            f"/api/v1/submissions/{sub_id}/compliance/reviews",
            json={
                "rule_id": "graphic_design_competition.ai_prohibition",
                "reviewer_decision": "dismissed_by_evaluator",
                "reviewer_note": "Confirmed authentic workflow via raw PSD layers and stage screenshots.",
                "related_evidence_ids": [ddata["evidence"][0]["id"]],
            },
        )
        assert post_rev.status_code == 201
        rev_data = post_rev.json()
        assert rev_data["review"]["reviewer_decision"] == "dismissed_by_evaluator"
        assert rev_data["rule_evaluation"]["compliance_status"] == ai_rule["compliance_status"]
        assert rev_data["rule_evaluation"]["latest_review_decision"] == "dismissed_by_evaluator"

        reviews_list = client.get(f"/api/v1/submissions/{sub_id}/compliance/reviews")
        assert reviews_list.status_code == 200
        assert reviews_list.json()["total"] == 1

        # 8. Report endpoints: inline JSON, downloadable JSON, and downloadable PDF!
        rep_json = client.get(f"/api/v1/submissions/{sub_id}/compliance/report")
        assert rep_json.status_code == 200
        jdoc = rep_json.json()
        for sec in (
            "section_1_submission_overview",
            "section_2_executive_summary",
            "section_3_deliverable_and_file_validation",
            "section_4_rule_by_rule_compliance",
            "section_5_confirmed_violations",
            "section_6_potential_violations_and_warnings",
            "section_7_manual_review_required",
            "section_8_unverified_and_unsupported_requirements",
            "section_9_penalties",
            "section_10_methodology_and_disclaimer",
        ):
            assert sec in jdoc
        assert jdoc["section_10_methodology_and_disclaimer"]["mandatory_disclaimer"] == MANDATORY_REPORT_DISCLAIMER
        # Verify traceability: every rule in Section 4 belongs to official registry & has evidence
        registry = get_rules_registry()
        valid_rule_ids = {r.rule_id for r in registry.get_competition("graphic_design_competition").rules}
        for rule_entry in jdoc["section_4_rule_by_rule_compliance"]:
            assert rule_entry["rule_id"] in valid_rule_ids
            assert rule_entry["rulebook_page"] >= 1
            assert len(rule_entry["evidence"]) >= 1
        # Verify refreshed report reflects the recorded human review!
        ai_in_report = next(
            r for r in jdoc["section_4_rule_by_rule_compliance"]
            if r["rule_id"] == "graphic_design_competition.ai_prohibition"
        )
        assert ai_in_report["human_review"]["latest_decision"] == "dismissed_by_evaluator"
        assert len(ai_in_report["human_review"]["history"]) == 1

        rep_pdf = client.get(f"/api/v1/submissions/{sub_id}/compliance/report?download=true")
        assert rep_pdf.status_code == 200
        assert rep_pdf.headers["content-type"].startswith("application/pdf")
        assert rep_pdf.content.startswith(b"%PDF-")
        pdf_reader = PdfReader(io.BytesIO(rep_pdf.content))
        assert len(pdf_reader.pages) >= 1
        extracted_text = " ".join(p.extract_text() or "" for p in pdf_reader.pages)
        assert sub_id in extracted_text
        assert "not a substitute for final human judgement" in extracted_text

        # 9. Verify earlier Stage 1/2/5 manifests were NOT overwritten!
        reports_dir = storage.submission_reports_dir(sub_id)
        assert (reports_dir / "stage1_processing_manifest.json").is_file()
        assert (reports_dir / "stage2_processing_manifest.json").is_file()
        assert (reports_dir / "stage5_ai_assessment_report.json").is_file()
        assert (reports_dir / "compliance_report.json").is_file()
        assert (reports_dir / "compliance_report.pdf").is_file()

        # 10. Idempotent rerun via POST /compliance/run
        def run_compliance_only(sid: str) -> str:
            db = TestSession()
            try:
                ComplianceEvaluator(
                    storage=storage, rules_registry=get_rules_registry(), settings=settings
                ).evaluate_submission(db, sid, job_id="rerun_cmp_2")
            finally:
                db.close()
            return "rerun_cmp_2"

        with patch("app.api.routes.compliance.enqueue_compliance_evaluation_job", side_effect=run_compliance_only):
            rerun_resp = client.post(f"/api/v1/submissions/{sub_id}/compliance/run")
        assert rerun_resp.status_code == 202
        comp_after = client.get(f"/api/v1/submissions/{sub_id}/compliance").json()
        assert comp_after["run"]["run_number"] == 2
    finally:
        app.dependency_overrides.clear()


def test_ambiguity_guarantees_and_partial_stage_failure_resilience(tmp_path: Path) -> None:
    """
    Explicit Section 21 verification:
    - Ambiguous rules never become confirmed violations.
    - Unspecified formats never become prohibited/violations.
    - Missing Stage 5 / partial failures never crash evaluation or mark rules violated.
    - Unsupported proprietary formats (.zpr) never fail the overall evaluation.
    """
    client, TestSession, storage, settings, _ = _setup_full_pipeline_client(tmp_path)

    def run_stage1_and_stage2_only_skipping_stage5(submission_id: str) -> str:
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
                s2.process_submission(db, submission_id, job_id=f"s2_{submission_id}")
                # Intentionally omit Stage 5 to test partial-evidence resilience!
                ev = ComplianceEvaluator(
                    storage=storage,
                    rules_registry=get_rules_registry(),
                    settings=settings,
                )
                ev.evaluate_submission(db, submission_id, job_id=f"cmp_{submission_id}")
        finally:
            db.close()
        return f"partial_{submission_id}"

    try:
        zip_payload = _zip_bytes(
            {
                "hero_sculpt.zpr": b"\x00\x01\x02ZBRUSH_PROPRIETARY_MODEL\xff\xfe\x00\x80",
                "renders/isometric.png": _make_png_bytes(seed=101),
                "renders/front.png": _make_png_bytes(seed=102),
                "renders/side.png": _make_png_bytes(seed=103),
                "renders/top.png": _make_png_bytes(seed=104),
            }
        )
        with patch(
            "app.api.routes.submissions.enqueue_stage1_job",
            side_effect=run_stage1_and_stage2_only_skipping_stage5,
        ):
            resp = client.post(
                "/api/v1/submissions",
                data={"competition_id": "3d_sculpting_battle"},
                files={"files": ("sculpt_proprietary.zip", zip_payload, "application/zip")},
            )
        assert resp.status_code == 201
        sub_id = resp.json()["submission"]["id"]

        comp = client.get(f"/api/v1/submissions/{sub_id}/compliance").json()
        # Evaluation completed cleanly despite unsupported .zpr and missing Stage 5!
        assert comp["compliance_status"] == "completed_with_warnings"
        assert comp["run"]["stage1_available"] is True
        assert comp["run"]["stage2_available"] is True
        assert comp["run"]["stage5_available"] is False
        assert comp["run"]["partial_evidence_warning"] is not None
        assert comp["counts"]["confirmed_violations"] == 0
        # Must NOT appear fully compliant when significant rules are unverified/manual_review!
        assert comp["overall_status"] == "requires_review"

        rules = client.get(f"/api/v1/submissions/{sub_id}/compliance/rules?page_size=50").json()["items"]
        assert len(rules) == 21  # Zero rules silently skipped!
        by_id = {r["rule_id"]: r for r in rules}
        # Missing Stage 5 -> AI rule marked not_verifiable (missing evidence != violation!)
        assert by_id["3d_sculpting_battle.external_assets_and_ai_prohibition"]["compliance_status"] == "not_verifiable"
        # Ambiguous rules never confirmed violation
        for r in rules:
            if r["is_ambiguous"]:
                assert r["compliance_status"] != "violation"
        # Unspecified extensions never violation
        assert by_id["3d_sculpting_battle.file_extensions_unspecified"]["compliance_status"] != "violation"
    finally:
        app.dependency_overrides.clear()
