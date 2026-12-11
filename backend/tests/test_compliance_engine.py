from datetime import datetime, timezone
import io
from pathlib import Path

from pypdf import PdfReader, PdfWriter
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.storage import StorageManager
from app.database.base import Base
from app.models.compliance import (
    ComplianceEvaluationRun,
    HumanReview,
    HumanReviewDecision,
    OverallComplianceStatus,
    RuleApplicability,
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
    AIAssessmentEvidence,
    AIAssessmentMetric,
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
from app.processing.compliance.base import (
    MANDATORY_REPORT_DISCLAIMER,
    RuleEvaluationDraft,
)
from app.processing.compliance.evaluator import ComplianceEvaluator
from app.processing.compliance.penalty_evaluator import evaluate_penalty_reference
from app.processing.compliance.report_generator import render_compliance_report_pdf
from app.processing.compliance.review_service import list_human_reviews, record_human_review
from app.processing.compliance.status import compute_counts, determine_overall_status
from app.rules.registry import get_rules_registry


def _make_session(tmp_path: Path) -> tuple[Session, StorageManager]:
    engine = create_engine(
        f"sqlite:///{tmp_path / 'unit_compliance.db'}",
        connect_args={"check_same_thread": False},
        future=True,
    )
    Base.metadata.create_all(bind=engine)
    SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False, expire_on_commit=False)
    storage = StorageManager(tmp_path / "storage")
    storage.ensure_directories()
    return SessionLocal(), storage


def _draft(
    rule_id: str,
    status: RuleComplianceStatus,
    *,
    requires_review: bool = False,
) -> RuleEvaluationDraft:
    from app.models.compliance import FindingSeverity

    return RuleEvaluationDraft(
        rule_id=rule_id,
        competition_id="photoshop_battle",
        rule_title=rule_id,
        rule_category="submission_requirements",
        rule_policy_status="conditional",
        rulebook_page=1,
        rule_number="1",
        original_wording="Original text",
        interpretation="Interpretation",
        applicability=(
            RuleApplicability.NOT_APPLICABLE
            if status == RuleComplianceStatus.NOT_APPLICABLE
            else RuleApplicability.APPLICABLE
        ),
        applicability_reason="Applicable",
        compliance_status=status,
        severity=FindingSeverity.INFO,
        explanation="Explanation",
        requires_human_review=requires_review,
    )


def test_overall_status_precedence_and_counts() -> None:
    # 1. Incomplete when Stage 1 unavailable
    res_inc = determine_overall_status(
        [_draft("r1", RuleComplianceStatus.COMPLIANT)],
        stage1_available=False,
    )
    assert res_inc.overall_status == OverallComplianceStatus.EVALUATION_INCOMPLETE

    # 2. Non-compliant beats potential_violations and manual_review
    res_nc = determine_overall_status(
        [
            _draft("r1", RuleComplianceStatus.COMPLIANT),
            _draft("r2", RuleComplianceStatus.VIOLATION),
            _draft("r3", RuleComplianceStatus.POTENTIAL_VIOLATION, requires_review=True),
            _draft("r4", RuleComplianceStatus.MANUAL_REVIEW, requires_review=True),
        ],
        stage1_available=True,
    )
    assert res_nc.overall_status == OverallComplianceStatus.NON_COMPLIANT
    assert res_nc.counts.confirmed_violations == 1
    assert res_nc.counts.potential_violations == 1
    assert res_nc.counts.manual_review_findings == 1
    # Manual review items must NOT be counted as violations
    assert res_nc.counts.deterministic_verified_denominator == 2
    assert res_nc.counts.deterministic_compliance_ratio == 50.0

    # 3. Potential violations beats requires_review
    res_pv = determine_overall_status(
        [
            _draft("r1", RuleComplianceStatus.COMPLIANT),
            _draft("r2", RuleComplianceStatus.POTENTIAL_VIOLATION, requires_review=True),
            _draft("r3", RuleComplianceStatus.MANUAL_REVIEW, requires_review=True),
        ],
        stage1_available=True,
    )
    assert res_pv.overall_status == OverallComplianceStatus.POTENTIAL_VIOLATIONS

    # 4. Requires review when manual review or many unverified rules exist (never falsely compliant!)
    res_unv = determine_overall_status(
        [
            _draft("r1", RuleComplianceStatus.COMPLIANT),
            _draft("r2", RuleComplianceStatus.NOT_VERIFIABLE),
            _draft("r3", RuleComplianceStatus.NOT_VERIFIABLE),
        ],
        stage1_available=True,
    )
    assert res_unv.overall_status == OverallComplianceStatus.REQUIRES_REVIEW

    # 5. Compliant with observations when minor observation exists and zero violations/manual review
    res_obs = determine_overall_status(
        [
            _draft("r1", RuleComplianceStatus.COMPLIANT),
            _draft("r2", RuleComplianceStatus.COMPLIANT),
            _draft("r3", RuleComplianceStatus.COMPLIANT),
            _draft("r4", RuleComplianceStatus.COMPLIANT),
            _draft("r5", RuleComplianceStatus.NOT_VERIFIABLE),
        ],
        stage1_available=True,
        has_non_critical_observations=True,
    )
    assert res_obs.overall_status == OverallComplianceStatus.COMPLIANT_WITH_OBSERVATIONS

    # 6. Fully compliant ONLY when every applicable rule is compliant with no observations
    res_ok = determine_overall_status(
        [
            _draft("r1", RuleComplianceStatus.COMPLIANT),
            _draft("r2", RuleComplianceStatus.COMPLIANT),
            _draft("r3", RuleComplianceStatus.NOT_APPLICABLE),
        ],
        stage1_available=True,
        has_non_critical_observations=False,
    )
    assert res_ok.overall_status == OverallComplianceStatus.COMPLIANT
    counts = compute_counts([_draft("r1", RuleComplianceStatus.COMPLIANT)])
    assert counts.total_applicable_rules == 1
    assert counts.verification_coverage_ratio == 100.0


def test_penalty_evaluator_preserves_rulebook_and_never_invents() -> None:
    registry = get_rules_registry()
    psb = registry.get_competition("photoshop_battle")

    # 1. Exact unambiguous calculation for PSB write-up word limit (+8 extra words => 2 pts)
    writeup_rule = registry.get_rule("photoshop_battle", "photoshop_battle.writeup_word_limit").rule
    pen = evaluate_penalty_reference(
        psb,
        writeup_rule,
        RuleComplianceStatus.VIOLATION,
        observed_numeric_excess=8.0,
    )
    assert pen is not None
    assert pen.penalty_id == "photoshop_battle.penalty_writeup_word_limit"
    assert pen.penalty_page == 1
    assert "100 words" in pen.penalty_wording
    assert pen.penalty_details["matched_tier"]["points_deducted"] == 2
    assert pen.penalty_details["requires_human_determination"] is False

    # 2. Potential violation NEVER applies penalty automatically
    ext_rule = registry.get_rule("photoshop_battle", "photoshop_battle.external_assets_prohibition").rule
    pen_pv = evaluate_penalty_reference(
        psb,
        ext_rule,
        RuleComplianceStatus.POTENTIAL_VIOLATION,
    )
    assert pen_pv is not None
    assert pen_pv.penalty_details["applied_to_confirmed_violation"] is False
    assert pen_pv.penalty_details["requires_human_determination"] is True
    assert pen_pv.penalty_details["matched_tier"] is None

    # 3. Rule without a penalty in the rulebook returns None (never invented!)
    typo_rule = registry.get_rule("photoshop_battle", "photoshop_battle.no_typography").rule
    assert evaluate_penalty_reference(psb, typo_rule, RuleComplianceStatus.VIOLATION) is None

    # 4. Ambiguous penalty schedule withholds automated calculation
    ogd = registry.get_competition("graphic_design_competition")
    ss_rule = registry.get_rule("graphic_design_competition", "graphic_design_competition.missing_screenshot_penalties").rule
    pen_amb = evaluate_penalty_reference(
        ogd,
        ss_rule,
        RuleComplianceStatus.VIOLATION,
        observed_numeric_excess=5.0,
    )
    assert pen_amb is not None
    assert pen_amb.penalty_details["ambiguity_flag"] is True
    assert pen_amb.penalty_details["matched_tier"] is None
    assert pen_amb.penalty_details["requires_human_determination"] is True


def test_stage5_red_flag_and_stage2_match_and_human_review_immutability(tmp_path: Path) -> None:
    db, storage = _make_session(tmp_path)
    try:
        sub = Submission(
            id="sub_unit_psb_01",
            competition_id="photoshop_battle",
            competition_name="Photoshop Battle",
            original_filename="psb_entry.zip",
            upload_mode=UploadMode.ZIP.value,
            status=SubmissionStatus.COMPLETED.value,
            original_storage_path="uploads/sub_unit_psb_01/original",
            processed_storage_path="processed/sub_unit_psb_01/stage1",
            total_files=3,
            uploaded_at=datetime(2026, 12, 11, 10, 0, tzinfo=timezone.utc),
        )
        db.add(sub)
        db.flush()

        f_psd = SubmissionFile(
            id="fil_psb_psd",
            submission_id=sub.id,
            original_path="work.psd",
            original_filename="work.psd",
            original_extension=".psd",
            detected_format="psd",
            mime_type="image/vnd.adobe.photoshop",
            file_category="source_design",
            detection_status=DetectionStatus.EXTENSION_MATCHES.value,
            size_bytes=2048,
            sha256="a" * 64,
            deliverable_category="original_psd",
            rule_policy_status="allowed",
            processing_status=FileProcessingOutcome.EXPLICITLY_PERMITTED.value,
            processed_filename="work.psd",
            processed_format="psd",
            metadata_json={"software_tags": ["Adobe Photoshop 2022"], "text_layer_count": 0},
        )
        f_pdf = SubmissionFile(
            id="fil_psb_pdf",
            submission_id=sub.id,
            original_path="writeup.pdf",
            original_filename="writeup.pdf",
            original_extension=".pdf",
            detected_format="pdf",
            mime_type="application/pdf",
            file_category="document",
            detection_status=DetectionStatus.EXTENSION_MATCHES.value,
            size_bytes=1024,
            sha256="b" * 64,
            deliverable_category="write_up_pdf",
            rule_policy_status="allowed",
            processing_status=FileProcessingOutcome.EXPLICITLY_PERMITTED.value,
            processed_filename="writeup.pdf",
            processed_format="pdf",
            metadata_json={"word_count": 108, "page_count": 1},
        )
        f_img = SubmissionFile(
            id="fil_psb_img",
            submission_id=sub.id,
            original_path="final_artwork.png",
            original_filename="final_artwork.png",
            original_extension=".png",
            detected_format="png",
            mime_type="image/png",
            file_category="image",
            detection_status=DetectionStatus.EXTENSION_MATCHES.value,
            size_bytes=4096,
            sha256="c" * 64,
            deliverable_category="final_image",
            rule_policy_status="unspecified",
            processing_status=FileProcessingOutcome.UNSPECIFIED.value,
            processed_filename="final_artwork.png",
            processed_format="png",
        )
        db.add_all([f_psd, f_pdf, f_img])
        db.flush()

        # Stage 2 run with naming + reverse image search match
        s2 = Stage2Run(
            id="s2_unit_01",
            submission_id=sub.id,
            run_number=1,
            status=Stage2Status.COMPLETED.value,
            competition_id=sub.competition_id,
            event_code="PSB",
            iit_code="47",
            is_temporary_iit_code=False,
            total_files_inspected=3,
            already_compliant_files=0,
            renamed_files=3,
            failed_renames=0,
            total_images_discovered=1,
            images_analysed=1,
            images_with_high_confidence_match=1,
            search_provider="google_vision",
            provider_configured=True,
        )
        db.add(s2)
        db.flush()

        for sf in (f_psd, f_pdf, f_img):
            db.add(
                FileRenameOperation(
                    submission_id=sub.id,
                    stage2_run_id=s2.id,
                    file_id=sf.id,
                    competition_id=sub.competition_id,
                    event_code="PSB",
                    iit_code="47",
                    is_temporary_iit_code=False,
                    original_path=sf.original_path,
                    original_filename=sf.original_filename,
                    expected_prefix="47_PSB_",
                    final_path=f"47_PSB_{sf.original_filename}",
                    final_filename=f"47_PSB_{sf.original_filename}",
                    status=RenameStatus.RENAMED.value,
                    rename_occurred=True,
                )
            )

        ext_img = ExtractedImage(
            id="img_unit_01",
            submission_id=sub.id,
            stage2_run_id=s2.id,
            parent_file_id=f_img.id,
            parent_original_path=f_img.original_path,
            image_location="standalone",
            extraction_method="direct",
            is_standalone=True,
        )
        db.add(ext_img)
        db.flush()

        srch = ImageSourceSearchJob(
            id="srch_unit_01",
            submission_id=sub.id,
            stage2_run_id=s2.id,
            extracted_image_id=ext_img.id,
            parent_file_id=f_img.id,
            search_provider="google_vision",
            search_status=ImageSearchStatus.MATCHES_FOUND.value,
            total_candidates_returned=1,
            high_confidence_match_count=1,
            top_match_classification=ConfidenceClassification.HIGH_CONFIDENCE.value,
            meets_threshold=True,
        )
        db.add(srch)
        db.flush()

        db.add(
            ImageSourceCandidate(
                search_job_id=srch.id,
                extracted_image_id=ext_img.id,
                rank=1,
                is_primary_result=True,
                source_page_url="https://example.com/stock/mountain",
                domain="example.com",
                match_type="full_matching_image",
                similarity_score=0.94,
                confidence_classification=ConfidenceClassification.HIGH_CONFIDENCE.value,
                meets_threshold=True,
            )
        )

        # Stage 5 run with 82% AI indicator red flag on final image
        s5 = Stage5Run(
            id="s5_unit_01",
            submission_id=sub.id,
            stage2_run_id=s2.id,
            run_number=1,
            status=Stage5RunStatus.COMPLETED.value,
            total_files=3,
            processed_files=3,
            assessed_files=3,
            red_flag_files=1,
            red_flag_threshold=70.0,
        )
        db.add(s5)
        db.flush()

        air = AIAssessmentRun(
            id="air_unit_img",
            stage5_run_id=s5.id,
            submission_id=sub.id,
            file_id=f_img.id,
            filename="47_PSB_final_artwork.png",
            relative_path="47_PSB_final_artwork.png",
            file_type="png",
            file_category="image",
            assessment_status=AssessmentStatus.ASSESSED.value,
            engine_used="image_forensics_engine",
            engine_version="1.0.0",
            overall_score=82.0,
            score_type="uncalibrated_forensic_composite",
            is_calibrated_probability=False,
            classification=ScoreClassification.HIGH_INDICATION.value,
            red_flag=True,
            evidence_sufficiency=AssessmentStatus.ASSESSED.value,
        )
        db.add(air)
        db.flush()

        db.add(
            AIAssessmentEvidence(
                assessment_run_id=air.id,
                submission_id=sub.id,
                file_id=f_img.id,
                evidence_type="ai_metadata_signature",
                evidence_description="Stable Diffusion generation parameters observed in PNG chunk.",
                severity="high_indicator",
            )
        )
        db.commit()

        evaluator = ComplianceEvaluator(
            storage=storage,
            rules_registry=get_rules_registry(),
            settings=Settings(),
        )
        run = evaluator.evaluate_submission(db, sub.id)

        assert run.total_rules_in_competition == 20  # All 20 PSB rules evaluated!
        evals = {
            r.rule_id: r
            for r in db.scalars(
                select(RuleEvaluation).where(RuleEvaluation.evaluation_run_id == run.id)
            ).all()
        }
        assert len(evals) == 20

        # AI rule: 82% -> potential_violation (NEVER violation!) with exact safe wording
        ai_eval = evals["photoshop_battle.ai_prohibition"]
        assert ai_eval.compliance_status == RuleComplianceStatus.POTENTIAL_VIOLATION.value
        assert ai_eval.requires_human_review is True
        assert "82%" in ai_eval.explanation
        assert "not proof of AI generation" in ai_eval.explanation
        assert "Human review is required" in ai_eval.explanation

        # Write-up word limit: 108 words > 100 -> violation + 2 pts penalty
        wu_eval = evals["photoshop_battle.writeup_word_limit"]
        assert wu_eval.compliance_status == RuleComplianceStatus.VIOLATION.value
        assert wu_eval.penalty_id == "photoshop_battle.penalty_writeup_word_limit"
        assert wu_eval.penalty_details_json["matched_tier"]["points_deducted"] == 2

        # Photoshop 2022 tag -> compliant
        ps_ver = evals["photoshop_battle.photoshop_version"]
        assert ps_ver.compliance_status == RuleComplianceStatus.COMPLIANT.value

        # Unspecified final image format (.png) -> NOT a violation!
        fmt_unspec = evals["photoshop_battle.final_image_format_unspecified"]
        assert fmt_unspec.compliance_status == RuleComplianceStatus.MANUAL_REVIEW.value
        assert fmt_unspec.compliance_status != RuleComplianceStatus.VIOLATION.value

        # Reverse image search match -> potential_violation, NOT automatic confirmed violation!
        ext_eval = evals["photoshop_battle.external_assets_prohibition"]
        assert ext_eval.compliance_status == RuleComplianceStatus.POTENTIAL_VIOLATION.value
        assert ext_eval.requires_human_review is True

        # Reports generated (both JSON & PDF!)
        assert run.json_report_path is not None
        assert run.pdf_report_path is not None
        pdf_file = storage.root / run.pdf_report_path
        assert pdf_file.is_file()
        assert pdf_file.read_bytes().startswith(b"%PDF-")
        pdf_text = " ".join(p.extract_text() or "" for p in PdfReader(str(pdf_file)).pages)
        assert "Section 1" in pdf_text
        assert "Section 10" in pdf_text
        assert "not a substitute for final human judgement" in pdf_text

        # Human review workflow: append-only & NEVER overwrites automated status
        rev1, reval_after1 = record_human_review(
            db,
            submission_id=sub.id,
            rule_id="photoshop_battle.ai_prohibition",
            reviewer_decision=HumanReviewDecision.NEEDS_ADDITIONAL_INFORMATION,
            reviewer_note="Requested raw screen recording.",
        )
        assert rev1.previous_decision == HumanReviewDecision.PENDING_REVIEW.value
        assert rev1.automated_status_snapshot == RuleComplianceStatus.POTENTIAL_VIOLATION.value
        assert reval_after1.compliance_status == RuleComplianceStatus.POTENTIAL_VIOLATION.value
        assert reval_after1.latest_review_decision == HumanReviewDecision.NEEDS_ADDITIONAL_INFORMATION.value

        rev2, reval_after2 = record_human_review(
            db,
            submission_id=sub.id,
            rule_id="photoshop_battle.ai_prohibition",
            reviewer_decision=HumanReviewDecision.DISMISSED_BY_EVALUATOR,
            reviewer_note="Verified hand-edited layers in PSD.",
        )
        assert rev2.previous_decision == HumanReviewDecision.NEEDS_ADDITIONAL_INFORMATION.value
        # Automated finding STILL preserved!
        assert reval_after2.compliance_status == RuleComplianceStatus.POTENTIAL_VIOLATION.value
        assert reval_after2.latest_review_decision == HumanReviewDecision.DISMISSED_BY_EVALUATOR.value

        history, total_hist = list_human_reviews(
            db, submission_id=sub.id, rule_id="photoshop_battle.ai_prohibition"
        )
        assert total_hist == 2
        assert len(history) == 2
    finally:
        db.close()
