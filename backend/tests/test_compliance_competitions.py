from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.storage import StorageManager
from app.database.base import Base
from app.models.compliance import (
    RuleComplianceStatus,
    RuleEvaluation,
)
from app.models.stage2 import (
    ConfidenceClassification,
    ExtractedImage,
    FileRenameOperation,
    ImageSearchStatus,
    ImageSourceCandidate,
    ImageSourceSearchJob,
    RenameStatus,
    Stage2Run,
    Stage2Status,
)
from app.models.stage5 import (
    AIAssessmentRun,
    AssessmentStatus,
    ScoreClassification,
    Stage5Run,
    Stage5RunStatus,
)
from app.models.submission import (
    DetectionStatus,
    FileProcessingOutcome,
    Submission,
    SubmissionFile,
    SubmissionStatus,
    UploadMode,
)
from app.processing.compliance.evaluator import ComplianceEvaluator
from app.rules.registry import get_rules_registry


def _init_db_and_storage(tmp_path: Path, name: str) -> tuple[Session, StorageManager]:
    engine = create_engine(
        f"sqlite:///{tmp_path / f'{name}.db'}",
        connect_args={"check_same_thread": False},
        future=True,
    )
    Base.metadata.create_all(bind=engine)
    SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False, expire_on_commit=False)
    storage = StorageManager(tmp_path / f"storage_{name}")
    storage.ensure_directories()
    return SessionLocal(), storage


def _add_file(
    db: Session,
    sub_id: str,
    file_id: str,
    rel_path: str,
    ext: str,
    fmt: str,
    cat: str,
    deliverable: str,
    *,
    policy: str = "allowed",
    proc_status: str = FileProcessingOutcome.EXPLICITLY_PERMITTED.value,
    metadata: dict | None = None,
) -> SubmissionFile:
    fname = rel_path.split("/")[-1]
    sf = SubmissionFile(
        id=file_id,
        submission_id=sub_id,
        original_path=rel_path,
        original_filename=fname,
        original_extension=ext,
        detected_format=fmt,
        mime_type="application/octet-stream",
        file_category=cat,
        detection_status=DetectionStatus.EXTENSION_MATCHES.value,
        size_bytes=2048,
        sha256="1" * 64,
        deliverable_category=deliverable,
        rule_policy_status=policy,
        processing_status=proc_status,
        processed_filename=fname,
        processed_format=fmt,
        metadata_json=metadata or {},
    )
    db.add(sf)
    return sf


def test_competition_photoshop_battle_fixture(tmp_path: Path) -> None:
    db, storage = _init_db_and_storage(tmp_path, "psb")
    try:
        sub = Submission(
            id="sub_comp_psb",
            competition_id="photoshop_battle",
            competition_name="Photoshop Battle",
            original_filename="psb_team.zip",
            upload_mode=UploadMode.ZIP.value,
            status=SubmissionStatus.COMPLETED.value,
            original_storage_path="uploads/sub_comp_psb/original",
            processed_storage_path="processed/sub_comp_psb/stage1",
            uploaded_at=datetime(2026, 12, 11, 10, 0, tzinfo=timezone.utc),
        )
        db.add(sub)
        f_psd = _add_file(
            db, sub.id, "f1", "source.psd", ".psd", "psd", "source_design", "original_psd",
            metadata={"software_tags": ["Adobe Photoshop 2022"], "text_layer_count": 0},
        )
        f_pdf = _add_file(
            db, sub.id, "f2", "writeup.pdf", ".pdf", "pdf", "document", "write_up_pdf",
            metadata={"word_count": 88, "page_count": 1},
        )
        f_final = _add_file(
            db, sub.id, "f3", "final_image.png", ".png", "png", "image", "final_image",
            policy="unspecified", proc_status=FileProcessingOutcome.UNSPECIFIED.value,
        )
        for i in range(1, 13):
            _add_file(
                db, sub.id, f"ss_{i}", f"screenshots/ss_{i:02d}.png", ".png", "png",
                "image", "progress_screenshots",
                policy="unspecified", proc_status=FileProcessingOutcome.UNSPECIFIED.value,
            )

        s2 = Stage2Run(
            id="s2_psb", submission_id=sub.id, run_number=1, status=Stage2Status.COMPLETED.value,
            competition_id=sub.competition_id, event_code="PSB", iit_code="47",
            is_temporary_iit_code=False, total_files_inspected=15, renamed_files=15,
            provider_configured=True, search_provider="google_vision", images_analysed=1,
            images_with_high_confidence_match=1,
        )
        db.add(s2)
        ext_img = ExtractedImage(
            id="img_psb_1", submission_id=sub.id, stage2_run_id=s2.id, parent_file_id=f_final.id,
            parent_original_path=f_final.original_path, extraction_method="direct", is_standalone=True,
        )
        db.add(ext_img)
        srch = ImageSourceSearchJob(
            id="srch_psb_1", submission_id=sub.id, stage2_run_id=s2.id, extracted_image_id=ext_img.id,
            parent_file_id=f_final.id, search_provider="google_vision",
            search_status=ImageSearchStatus.MATCHES_FOUND.value, high_confidence_match_count=1,
            meets_threshold=True,
        )
        db.add(srch)
        db.add(
            ImageSourceCandidate(
                search_job_id=srch.id, extracted_image_id=ext_img.id, rank=1, is_primary_result=True,
                source_page_url="https://unsplash.com/photos/sample", domain="unsplash.com",
                similarity_score=0.91, confidence_classification=ConfidenceClassification.HIGH_CONFIDENCE.value,
                meets_threshold=True,
            )
        )

        s5 = Stage5Run(
            id="s5_psb", submission_id=sub.id, stage2_run_id=s2.id, run_number=1,
            status=Stage5RunStatus.COMPLETED.value, total_files=15, processed_files=15,
            assessed_files=15, red_flag_files=1, red_flag_threshold=70.0,
        )
        db.add(s5)
        db.add(
            AIAssessmentRun(
                stage5_run_id=s5.id, submission_id=sub.id, file_id=f_final.id,
                filename="47_PSB_final_image.png", relative_path="47_PSB_final_image.png",
                file_type="png", file_category="image", assessment_status=AssessmentStatus.ASSESSED.value,
                engine_used="image_forensics_engine", engine_version="1.0.0",
                overall_score=79.5, classification=ScoreClassification.HIGH_INDICATION.value,
                red_flag=True, evidence_sufficiency=AssessmentStatus.ASSESSED.value,
            )
        )
        db.commit()

        run = ComplianceEvaluator(storage=storage).evaluate_submission(db, sub.id)
        evals = {
            r.rule_id: r
            for r in db.scalars(select(RuleEvaluation).where(RuleEvaluation.evaluation_run_id == run.id)).all()
        }
        assert evals["photoshop_battle.submission_deliverables"].compliance_status == RuleComplianceStatus.COMPLIANT.value
        assert evals["photoshop_battle.writeup_word_limit"].compliance_status == RuleComplianceStatus.COMPLIANT.value
        assert evals["photoshop_battle.ai_prohibition"].compliance_status == RuleComplianceStatus.POTENTIAL_VIOLATION.value
        assert evals["photoshop_battle.external_assets_prohibition"].compliance_status == RuleComplianceStatus.POTENTIAL_VIOLATION.value
        assert evals["photoshop_battle.screenshot_delay_penalty"].compliance_status == RuleComplianceStatus.MANUAL_REVIEW.value
        assert evals["photoshop_battle.screenshot_delay_penalty"].is_ambiguous is True
        # No cross-competition contamination
        assert all(rid.startswith("photoshop_battle.") for rid in evals)
    finally:
        db.close()


def test_competition_3d_sculpting_fixture_with_proprietary_and_ambiguity(tmp_path: Path) -> None:
    db, storage = _init_db_and_storage(tmp_path, "3ds")
    try:
        sub = Submission(
            id="sub_comp_3ds",
            competition_id="3d_sculpting_battle",
            competition_name="3D Sculpting Battle",
            original_filename="sculpt_entry.zip",
            upload_mode=UploadMode.ZIP.value,
            status=SubmissionStatus.COMPLETED_WITH_WARNINGS.value,
            original_storage_path="uploads/sub_comp_3ds/original",
            processed_storage_path="processed/sub_comp_3ds/stage1",
        )
        db.add(sub)
        _add_file(
            db, sub.id, "m1", "creature.blend", ".blend", "blend", "model_3d", "raw_3d_model",
            policy="unspecified", proc_status=FileProcessingOutcome.UNSPECIFIED.value,
            metadata={"mesh_count": 3, "vertex_count": 24000, "face_count": 23800},
        )
        f_zpr = _add_file(
            db, sub.id, "m2", "backup_sculpt.zpr", ".zpr", "zpr", "model_3d", "raw_3d_model",
            policy="unspecified", proc_status=FileProcessingOutcome.MANUAL_REVIEW_REQUIRED.value,
        )
        for view in ("isometric", "front", "side", "top"):
            _add_file(
                db, sub.id, f"r_{view}", f"renders/{view}_view.png", ".png", "png",
                "image", "orthographic_and_isometric_renders",
                policy="unspecified", proc_status=FileProcessingOutcome.UNSPECIFIED.value,
            )
        _add_file(
            db, sub.id, "ss1", "screenshots/progress_01.png", ".png", "png",
            "image", "progress_screenshots",
            policy="unspecified", proc_status=FileProcessingOutcome.UNSPECIFIED.value,
        )

        s2 = Stage2Run(
            id="s2_3ds", submission_id=sub.id, run_number=1, status=Stage2Status.COMPLETED.value,
            competition_id=sub.competition_id, event_code="3DS", iit_code="47",
            is_temporary_iit_code=False, total_files_inspected=7, renamed_files=7,
            provider_configured=False, search_provider="none",
        )
        db.add(s2)
        s5 = Stage5Run(
            id="s5_3ds", submission_id=sub.id, stage2_run_id=s2.id, run_number=1,
            status=Stage5RunStatus.COMPLETED_WITH_WARNINGS.value, total_files=7,
            processed_files=7, assessed_files=5, not_assessable_files=1,
            insufficient_evidence_files=1, red_flag_files=0,
        )
        db.add(s5)
        db.add(
            AIAssessmentRun(
                stage5_run_id=s5.id, submission_id=sub.id, file_id=f_zpr.id,
                filename="47_3DS_backup_sculpt.zpr", relative_path="47_3DS_backup_sculpt.zpr",
                file_type="zpr", file_category="model_3d",
                assessment_status=AssessmentStatus.NOT_ASSESSABLE.value,
                engine_used="unassigned", engine_version="1.0.0",
                evidence_sufficiency=AssessmentStatus.NOT_ASSESSABLE.value,
                sufficiency_reason="Unsupported proprietary ZBrush format.",
            )
        )
        db.commit()

        run = ComplianceEvaluator(storage=storage).evaluate_submission(db, sub.id)
        evals = {
            r.rule_id: r
            for r in db.scalars(select(RuleEvaluation).where(RuleEvaluation.evaluation_run_id == run.id)).all()
        }
        assert len(evals) == 21  # All 21 3DS rules evaluated; proprietary .zpr did NOT fail evaluation!
        assert evals["3d_sculpting_battle.submission_deliverables"].compliance_status == RuleComplianceStatus.COMPLIANT.value
        assert evals["3d_sculpting_battle.no_2d_artworks"].compliance_status == RuleComplianceStatus.COMPLIANT.value
        # Contradictory external asset / brush rules MUST stay manual_review with ambiguity preserved
        for amb_id in (
            "3d_sculpting_battle.external_brushes_and_declaration",
            "3d_sculpting_battle.declaration_omission_dq",
            "3d_sculpting_battle.external_assets_and_ai_prohibition",
            "3d_sculpting_battle.screenshot_delay_penalty",
        ):
            assert evals[amb_id].compliance_status != RuleComplianceStatus.VIOLATION.value
            assert evals[amb_id].is_ambiguous is True
            assert evals[amb_id].requires_human_review is True
        # Unspecified file extensions must NOT be violations
        assert evals["3d_sculpting_battle.file_extensions_unspecified"].compliance_status == RuleComplianceStatus.MANUAL_REVIEW.value
    finally:
        db.close()


def test_competition_graphic_design_fixture(tmp_path: Path) -> None:
    db, storage = _init_db_and_storage(tmp_path, "ogd")
    try:
        sub = Submission(
            id="sub_comp_ogd",
            competition_id="graphic_design_competition",
            competition_name="Graphic Design Competition",
            original_filename="ogd_submission.zip",
            upload_mode=UploadMode.ZIP.value,
            status=SubmissionStatus.COMPLETED.value,
            original_storage_path="uploads/sub_comp_ogd/original",
            processed_storage_path="processed/sub_comp_ogd/stage1",
            uploaded_at=datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc),
        )
        db.add(sub)
        _add_file(db, sub.id, "o1", "raw/design.psd", ".psd", "psd", "source_design", "original_software_file")
        f_jpg = _add_file(db, sub.id, "o2", "final_poster.jpeg", ".jpeg", "jpeg", "image", "final_jpeg")
        _add_file(db, sub.id, "o3", "description.pdf", ".pdf", "pdf", "document", "work_description", policy="unspecified")
        for i in range(1, 4):
            _add_file(db, sub.id, f"os_{i}", f"raw/stage_{i}.png", ".png", "png", "image", "work_stages_screenshots", policy="unspecified")

        s2 = Stage2Run(
            id="s2_ogd", submission_id=sub.id, run_number=1, status=Stage2Status.COMPLETED.value,
            competition_id=sub.competition_id, event_code="OGD", iit_code="47",
            is_temporary_iit_code=False, total_files_inspected=6, already_compliant_files=6,
            renamed_files=0, failed_renames=0, provider_configured=False, search_provider="none",
        )
        db.add(s2)
        s5 = Stage5Run(
            id="s5_ogd", submission_id=sub.id, stage2_run_id=s2.id, run_number=1,
            status=Stage5RunStatus.COMPLETED.value, total_files=6, processed_files=6,
            assessed_files=6, red_flag_files=0,
        )
        db.add(s5)
        db.add(
            AIAssessmentRun(
                stage5_run_id=s5.id, submission_id=sub.id, file_id=f_jpg.id,
                filename="47_OGD_final_poster.jpeg", relative_path="47_OGD_final_poster.jpeg",
                file_type="jpeg", file_category="image", assessment_status=AssessmentStatus.ASSESSED.value,
                engine_used="image_forensics_engine", engine_version="1.0.0",
                overall_score=18.0, classification=ScoreClassification.LOW_INDICATION.value,
                red_flag=False, evidence_sufficiency=AssessmentStatus.ASSESSED.value,
            )
        )
        db.commit()

        run = ComplianceEvaluator(storage=storage).evaluate_submission(db, sub.id)
        evals = {
            r.rule_id: r
            for r in db.scalars(select(RuleEvaluation).where(RuleEvaluation.evaluation_run_id == run.id)).all()
        }
        assert len(evals) == 10
        assert evals["graphic_design_competition.source_and_jpeg_formats"].compliance_status == RuleComplianceStatus.COMPLIANT.value
        assert evals["graphic_design_competition.zip_folder_structure"].compliance_status == RuleComplianceStatus.COMPLIANT.value
        assert evals["graphic_design_competition.submission_instructions_deferred"].compliance_status == RuleComplianceStatus.COMPLIANT.value
        assert evals["graphic_design_competition.late_submission_penalties"].compliance_status == RuleComplianceStatus.COMPLIANT.value
        # Low AI score does NOT prove human creation -> manual_review!
        assert evals["graphic_design_competition.ai_prohibition"].compliance_status == RuleComplianceStatus.MANUAL_REVIEW.value
        # Overlapping missing screenshot penalty boundary at 5 preserved as manual_review
        assert evals["graphic_design_competition.missing_screenshot_penalties"].compliance_status == RuleComplianceStatus.MANUAL_REVIEW.value
        assert evals["graphic_design_competition.missing_screenshot_penalties"].is_ambiguous is True
        # Unspecified external assets preserved as manual_review
        assert evals["graphic_design_competition.external_assets_unspecified"].compliance_status == RuleComplianceStatus.MANUAL_REVIEW.value
    finally:
        db.close()


def test_competition_3d_animation_fixture_and_p7_p8_contradiction(tmp_path: Path) -> None:
    db, storage = _init_db_and_storage(tmp_path, "o3da")
    try:
        sub = Submission(
            id="sub_comp_o3da",
            competition_id="3d_animation_competition",
            competition_name="3D Animation Competition",
            original_filename="anim_entry.zip",
            upload_mode=UploadMode.ZIP.value,
            status=SubmissionStatus.COMPLETED.value,
            original_storage_path="uploads/sub_comp_o3da/original",
            processed_storage_path="processed/sub_comp_o3da/stage1",
            uploaded_at=datetime(2026, 12, 22, 10, 0, tzinfo=timezone.utc),
        )
        db.add(sub)
        _add_file(
            db, sub.id, "a1", "final_animation.mp4", ".mp4", "mp4", "video", "final_animation_mp4",
            metadata={"duration_seconds": 10.04, "audio_stream_count": 1},
        )
        _add_file(
            db, sub.id, "a2", "scene.blend", ".blend", "blend", "model_3d", "original_software_file",
            policy="unspecified",
        )
        for i in range(1, 4):
            _add_file(db, sub.id, f"as_{i}", f"stages/stage_{i}.png", ".png", "png", "image", "work_stage_screenshots", policy="unspecified")
        _add_file(db, sub.id, "ad_1", "daily/daily_01.png", ".png", "png", "image", "daily_screenshots", policy="unspecified")

        s2 = Stage2Run(
            id="s2_o3da", submission_id=sub.id, run_number=1, status=Stage2Status.COMPLETED.value,
            competition_id=sub.competition_id, event_code="O3DA", iit_code="47",
            is_temporary_iit_code=False, total_files_inspected=6, renamed_files=6,
            provider_configured=False, search_provider="none",
        )
        db.add(s2)
        db.commit()

        run = ComplianceEvaluator(storage=storage).evaluate_submission(db, sub.id)
        evals = {
            r.rule_id: r
            for r in db.scalars(select(RuleEvaluation).where(RuleEvaluation.evaluation_run_id == run.id)).all()
        }
        assert len(evals) == 22
        assert evals["3d_animation_competition.animation_duration_10s"].compliance_status == RuleComplianceStatus.COMPLIANT.value
        assert evals["3d_animation_competition.clip_length_matches_final"].compliance_status == RuleComplianceStatus.COMPLIANT.value
        # Page 7 vs Page 8 external asset contradiction MUST remain manual_review with conflicts preserved!
        for conflict_rule in (
            "3d_animation_competition.no_external_material_general",
            "3d_animation_competition.all_3d_no_external_assets_general",
            "3d_animation_competition.external_assets_conditional",
            "3d_animation_competition.external_assets_transparency",
        ):
            assert evals[conflict_rule].compliance_status == RuleComplianceStatus.MANUAL_REVIEW.value
            assert evals[conflict_rule].is_ambiguous is True
            assert len(evals[conflict_rule].conflicting_rule_ids_json) >= 1
        # Stage 5 missing -> AI policy is not_verifiable (missing evidence != violation!)
        assert evals["3d_animation_competition.ai_prohibition"].compliance_status == RuleComplianceStatus.NOT_VERIFIABLE.value
    finally:
        db.close()


def test_competition_design_marathon_fixture_and_temporary_iit_37(tmp_path: Path) -> None:
    db, storage = _init_db_and_storage(tmp_path, "dm")
    try:
        sub = Submission(
            id="sub_comp_dm",
            competition_id="design_marathon",
            competition_name="Design Marathon",
            original_filename="dm_team.zip",
            upload_mode=UploadMode.ZIP.value,
            status=SubmissionStatus.COMPLETED.value,
            original_storage_path="uploads/sub_comp_dm/original",
            processed_storage_path="processed/sub_comp_dm/stage1",
            uploaded_at=datetime(2026, 12, 27, 4, 0, tzinfo=timezone.utc),  # 9:30 AM IST < 10:00 AM IST deadline
        )
        db.add(sub)
        _add_file(db, sub.id, "d1", "raw/project1.psd", ".psd", "psd", "source_design", "original_software_file")
        f_jpg = _add_file(db, sub.id, "d2", "final_project1.jpeg", ".jpeg", "jpeg", "image", "final_jpeg")
        _add_file(db, sub.id, "d3", "description.pdf", ".pdf", "pdf", "document", "project_description", policy="unspecified")
        # 18 screenshots across 6 laptops (3 per laptop for 6 participants!)
        idx = 0
        for laptop in range(1, 7):
            for shot in range(1, 4):
                idx += 1
                _add_file(
                    db, sub.id, f"dss_{idx}", f"raw/laptop_{laptop}_stage_{shot}.png",
                    ".png", "png", "image", "work_stages_and_screenshots", policy="unspecified",
                )

        # Temporary IIT code 37 configured for offline Design Marathon!
        s2 = Stage2Run(
            id="s2_dm", submission_id=sub.id, run_number=1, status=Stage2Status.COMPLETED.value,
            competition_id=sub.competition_id, event_code="DM", iit_code="37",
            is_temporary_iit_code=True, iit_code_source="configured_temporary",
            iit_code_note="TEMPORARY fixed IIT code '37' for Design Marathon.",
            total_files_inspected=21, renamed_files=21, failed_renames=0,
            provider_configured=False, search_provider="none",
        )
        db.add(s2)
        s5 = Stage5Run(
            id="s5_dm", submission_id=sub.id, stage2_run_id=s2.id, run_number=1,
            status=Stage5RunStatus.COMPLETED.value, total_files=21, processed_files=21,
            assessed_files=21, red_flag_files=1, red_flag_threshold=70.0,
        )
        db.add(s5)
        db.add(
            AIAssessmentRun(
                stage5_run_id=s5.id, submission_id=sub.id, file_id=f_jpg.id,
                filename="37_DM_final_project1.jpeg", relative_path="37_DM_final_project1.jpeg",
                file_type="jpeg", file_category="image", assessment_status=AssessmentStatus.ASSESSED.value,
                engine_used="image_forensics_engine", engine_version="1.0.0",
                overall_score=85.0, classification=ScoreClassification.HIGH_INDICATION.value,
                red_flag=True, evidence_sufficiency=AssessmentStatus.ASSESSED.value,
            )
        )
        db.commit()

        run = ComplianceEvaluator(storage=storage).evaluate_submission(db, sub.id)
        evals = {
            r.rule_id: r
            for r in db.scalars(select(RuleEvaluation).where(RuleEvaluation.evaluation_run_id == run.id)).all()
        }
        assert len(evals) == 13
        # Temporary IIT code 37 MUST NOT be a violation and must be explicitly labelled TEMPORARY
        naming_eval = evals["design_marathon.submission_instructions_deferred"]
        assert naming_eval.compliance_status == RuleComplianceStatus.COMPLIANT.value
        assert "TEMPORARY" in naming_eval.explanation
        assert run.metadata_json["iit_code"] == "37"
        assert run.metadata_json["iit_code_status"] == "TEMPORARY"
        # External assets explicitly allowed
        assert evals["design_marathon.external_assets_allowed"].compliance_status == RuleComplianceStatus.COMPLIANT.value
        # GenAI prohibited -> 85% red flag yields potential_violation (NOT violation!)
        assert evals["design_marathon.external_assets_and_genai_policy"].compliance_status == RuleComplianceStatus.POTENTIAL_VIOLATION.value
        # ZIP structure compliant
        assert evals["design_marathon.zip_folder_structure"].compliance_status == RuleComplianceStatus.COMPLIANT.value
        # 18 screenshots across 6 laptops -> manual_review (never falsely violated!)
        assert evals["design_marathon.screenshot_count"].compliance_status == RuleComplianceStatus.MANUAL_REVIEW.value
        # Non-2D deliverable ambiguity preserved
        assert evals["design_marathon.source_and_jpeg_formats"].is_ambiguous is True
        assert evals["design_marathon.source_and_jpeg_formats"].compliance_status != RuleComplianceStatus.VIOLATION.value
    finally:
        db.close()


def test_all_86_rules_covered_without_duplication_across_all_5_competitions() -> None:
    registry = get_rules_registry()
    total = sum(
        len(registry.get_competition(cid).rules)
        for cid in (
            "photoshop_battle",
            "3d_sculpting_battle",
            "graphic_design_competition",
            "3d_animation_competition",
            "design_marathon",
        )
    )
    assert total == 86
