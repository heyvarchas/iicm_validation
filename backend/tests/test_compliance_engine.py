from datetime import datetime, timezone
import io
import json
from pathlib import Path
from unittest.mock import patch

from pypdf import PdfReader, PdfWriter
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.storage import StorageManager
from app.database.base import Base
from app.models.compliance import (
    ComplianceEvaluationRun,
    ComplianceRunStatus,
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
from app.processing.compliance.evidence_mapper import build_evaluation_context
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


def _extract_pdf_link_uris(pdf_reader: PdfReader) -> set[str]:
    uris: set[str] = set()
    for page in pdf_reader.pages:
        annots = page.get("/Annots") or []
        for annot_ref in annots:
            annot = annot_ref.get_object()
            action = annot.get("/A")
            if action and action.get("/URI"):
                uris.add(str(action.get("/URI")))
    return uris


def test_reverse_image_primary_cap_and_source_urls_in_json_and_pdf(tmp_path: Path) -> None:
    """
    Verify:
    - Only `is_primary_result=True` candidates are included in `high_confidence_matches`.
    - Maximum of 2 primary results per image is strictly preserved even if >2 candidates exist.
    - Actual `source_page_url` values (never domain substitutes) appear in Section 3 JSON
      and as readable, clickable URI links in the consolidated PDF.
    """
    db, storage = _make_session(tmp_path)
    try:
        sub = Submission(
            id="sub_unit_ris_01",
            competition_id="photoshop_battle",
            competition_name="Photoshop Battle",
            original_filename="psb_ris.zip",
            upload_mode=UploadMode.ZIP.value,
            status=SubmissionStatus.COMPLETED.value,
            original_storage_path="uploads/sub_unit_ris_01/original",
            processed_storage_path="processed/sub_unit_ris_01/stage1",
            total_files=1,
            uploaded_at=datetime(2026, 12, 11, 10, 0, tzinfo=timezone.utc),
        )
        db.add(sub)
        db.flush()

        f_img = SubmissionFile(
            id="fil_ris_img",
            submission_id=sub.id,
            original_path="final_artwork.png",
            original_filename="final_artwork.png",
            original_extension=".png",
            detected_format="png",
            mime_type="image/png",
            file_category="image",
            detection_status=DetectionStatus.EXTENSION_MATCHES.value,
            size_bytes=4096,
            sha256="d" * 64,
            deliverable_category="final_image",
            rule_policy_status="unspecified",
            processing_status=FileProcessingOutcome.UNSPECIFIED.value,
            processed_filename="final_artwork.png",
            processed_format="png",
        )
        db.add(f_img)
        db.flush()

        s2 = Stage2Run(
            id="s2_ris_01",
            submission_id=sub.id,
            run_number=1,
            status=Stage2Status.COMPLETED.value,
            competition_id=sub.competition_id,
            event_code="PSB",
            iit_code="47",
            is_temporary_iit_code=False,
            total_files_inspected=1,
            already_compliant_files=0,
            renamed_files=1,
            failed_renames=0,
            total_images_discovered=1,
            images_analysed=1,
            images_with_high_confidence_match=1,
            search_provider="google_vision",
            provider_configured=True,
        )
        db.add(s2)
        db.flush()

        db.add(
            FileRenameOperation(
                submission_id=sub.id,
                stage2_run_id=s2.id,
                file_id=f_img.id,
                competition_id=sub.competition_id,
                event_code="PSB",
                iit_code="47",
                is_temporary_iit_code=False,
                original_path=f_img.original_path,
                original_filename=f_img.original_filename,
                expected_prefix="47_PSB_",
                final_path="47_PSB_final_artwork.png",
                final_filename="47_PSB_final_artwork.png",
                status=RenameStatus.RENAMED.value,
                rename_occurred=True,
            )
        )

        ext_img = ExtractedImage(
            id="img_ris_01",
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
            id="srch_ris_01",
            submission_id=sub.id,
            stage2_run_id=s2.id,
            extracted_image_id=ext_img.id,
            parent_file_id=f_img.id,
            search_provider="google_vision",
            search_status=ImageSearchStatus.MATCHES_FOUND.value,
            total_candidates_returned=4,
            high_confidence_match_count=2,
            top_match_classification=ConfidenceClassification.HIGH_CONFIDENCE.value,
            meets_threshold=True,
        )
        db.add(srch)
        db.flush()

        url_1 = "https://stock.example.org/photos/alpine-peak-01"
        url_2 = "https://archive.example.net/gallery/alpine-peak-02"
        url_3_non_primary = "https://overflow.example.com/non-primary-match-03"
        url_4_excess_primary = "https://overflow.example.com/excess-primary-match-04"

        db.add_all(
            [
                ImageSourceCandidate(
                    search_job_id=srch.id,
                    extracted_image_id=ext_img.id,
                    rank=1,
                    is_primary_result=True,
                    source_page_url=url_1,
                    domain="stock.example.org",
                    match_type="full_matching_image",
                    similarity_score=0.96,
                    confidence_classification=ConfidenceClassification.HIGH_CONFIDENCE.value,
                    meets_threshold=True,
                ),
                ImageSourceCandidate(
                    search_job_id=srch.id,
                    extracted_image_id=ext_img.id,
                    rank=2,
                    is_primary_result=True,
                    source_page_url=url_2,
                    domain="archive.example.net",
                    match_type="full_matching_image",
                    similarity_score=0.92,
                    confidence_classification=ConfidenceClassification.HIGH_CONFIDENCE.value,
                    meets_threshold=True,
                ),
                ImageSourceCandidate(
                    search_job_id=srch.id,
                    extracted_image_id=ext_img.id,
                    rank=3,
                    is_primary_result=False,
                    source_page_url=url_3_non_primary,
                    domain="overflow.example.com",
                    match_type="full_matching_image",
                    similarity_score=0.90,
                    confidence_classification=ConfidenceClassification.HIGH_CONFIDENCE.value,
                    meets_threshold=True,
                ),
                ImageSourceCandidate(
                    search_job_id=srch.id,
                    extracted_image_id=ext_img.id,
                    rank=4,
                    is_primary_result=True,
                    source_page_url=url_4_excess_primary,
                    domain="overflow.example.com",
                    match_type="full_matching_image",
                    similarity_score=0.89,
                    confidence_classification=ConfidenceClassification.HIGH_CONFIDENCE.value,
                    meets_threshold=True,
                ),
            ]
        )

        s5 = Stage5Run(
            id="s5_ris_01",
            submission_id=sub.id,
            stage2_run_id=s2.id,
            run_number=1,
            status=Stage5RunStatus.COMPLETED.value,
            total_files=1,
            processed_files=1,
            assessed_files=1,
            red_flag_files=0,
            red_flag_threshold=70.0,
        )
        db.add(s5)
        db.flush()

        db.add(
            AIAssessmentRun(
                id="air_ris_img",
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
                overall_score=18.0,
                score_type="heuristic_composite_indicator",
                is_calibrated_probability=False,
                classification=ScoreClassification.LOW_INDICATION.value,
                red_flag=False,
                evidence_sufficiency=AssessmentStatus.ASSESSED.value,
            )
        )
        db.commit()

        settings = Settings(reverse_image_search_max_primary_matches=2)
        evaluator = ComplianceEvaluator(
            storage=storage,
            rules_registry=get_rules_registry(),
            settings=settings,
        )
        run = evaluator.evaluate_submission(db, sub.id)

        assert run.json_report_path is not None
        assert run.pdf_report_path is not None

        # Verify JSON Section 3 & Section 6
        jdoc = json.loads((storage.root / run.json_report_path).read_text(encoding="utf-8"))
        s3_sources = jdoc["section_3_deliverable_and_file_validation"][0]["stage2_image_sources"]
        assert s3_sources["high_confidence_matches_count"] == 2
        assert s3_sources["source_page_urls"] == [url_1, url_2]
        assert len(s3_sources["primary_source_matches"]) == 2
        assert [m["source_page_url"] for m in s3_sources["primary_source_matches"]] == [url_1, url_2]
        assert url_3_non_primary not in s3_sources["source_page_urls"]
        assert url_4_excess_primary not in s3_sources["source_page_urls"]

        s6_urls = [
            url
            for pv in jdoc["section_6_potential_violations_and_warnings"]
            for url in pv.get("matched_source_urls", [])
        ]
        assert url_1 in s6_urls
        assert url_2 in s6_urls
        assert url_3_non_primary not in s6_urls
        assert url_4_excess_primary not in s6_urls

        # Verify PDF text AND clickable link annotations
        pdf_reader = PdfReader(str(storage.root / run.pdf_report_path))
        pdf_text = " ".join(p.extract_text() or "" for p in pdf_reader.pages)
        pdf_uris = _extract_pdf_link_uris(pdf_reader)
        assert url_1 in pdf_text
        assert url_2 in pdf_text
        assert url_3_non_primary not in pdf_text
        assert url_4_excess_primary not in pdf_text
        assert url_1 in pdf_uris
        assert url_2 in pdf_uris
        assert url_3_non_primary not in pdf_uris
        assert url_4_excess_primary not in pdf_uris
    finally:
        db.close()


def test_compliance_report_final_status_and_failure_preservation(tmp_path: Path) -> None:
    """
    Verify:
    - Clean evaluation writes `completed` (never `generating_report`) into JSON & PDF.
    - Partial-warning evaluation writes `completed_with_warnings` into JSON & PDF.
    - PDF rendering failure downgrades status to `completed_with_warnings` in DB & JSON.
    - Unhandled evaluation exception marks run `failed` (never `completed`).
    """
    db, storage = _make_session(tmp_path)
    try:
        # Case A: clean completed run (Stage 1, Stage 2 configured, Stage 5 completed)
        sub_clean = Submission(
            id="sub_stat_clean",
            competition_id="photoshop_battle",
            competition_name="Photoshop Battle",
            original_filename="clean.zip",
            upload_mode=UploadMode.ZIP.value,
            status=SubmissionStatus.COMPLETED.value,
            original_storage_path="uploads/sub_stat_clean/original",
            processed_storage_path="processed/sub_stat_clean/stage1",
            total_files=1,
            uploaded_at=datetime(2026, 12, 11, 10, 0, tzinfo=timezone.utc),
        )
        db.add(sub_clean)
        db.flush()
        s2_clean = Stage2Run(
            id="s2_stat_clean",
            submission_id=sub_clean.id,
            run_number=1,
            status=Stage2Status.COMPLETED.value,
            competition_id=sub_clean.competition_id,
            event_code="PSB",
            iit_code="47",
            is_temporary_iit_code=False,
            search_provider="google_vision",
            provider_configured=True,
        )
        db.add(s2_clean)
        db.flush()
        db.add(
            Stage5Run(
                id="s5_stat_clean",
                submission_id=sub_clean.id,
                stage2_run_id=s2_clean.id,
                run_number=1,
                status=Stage5RunStatus.COMPLETED.value,
                total_files=0,
                processed_files=0,
                assessed_files=0,
            )
        )
        db.commit()

        evaluator = ComplianceEvaluator(
            storage=storage,
            rules_registry=get_rules_registry(),
            settings=Settings(),
        )
        run_clean = evaluator.evaluate_submission(db, sub_clean.id)
        assert run_clean.evaluation_status == ComplianceRunStatus.COMPLETED.value

        j_clean = json.loads((storage.root / run_clean.json_report_path).read_text(encoding="utf-8"))
        assert (
            j_clean["section_1_submission_overview"]["processing_completion_status"][
                "compliance_evaluation_status"
            ]
            == ComplianceRunStatus.COMPLETED.value
        )
        pdf_clean_text = " ".join(
            p.extract_text() or "" for p in PdfReader(str(storage.root / run_clean.pdf_report_path)).pages
        )
        assert "Compliance: completed" in pdf_clean_text
        assert "generating_report" not in pdf_clean_text

        # Case B: partial warning run (missing Stage 2 & Stage 5 -> completed_with_warnings)
        sub_warn = Submission(
            id="sub_stat_warn",
            competition_id="photoshop_battle",
            competition_name="Photoshop Battle",
            original_filename="warn.zip",
            upload_mode=UploadMode.ZIP.value,
            status=SubmissionStatus.COMPLETED.value,
            original_storage_path="uploads/sub_stat_warn/original",
            processed_storage_path="processed/sub_stat_warn/stage1",
            total_files=0,
            uploaded_at=datetime(2026, 12, 11, 10, 0, tzinfo=timezone.utc),
        )
        db.add(sub_warn)
        db.commit()

        run_warn = evaluator.evaluate_submission(db, sub_warn.id)
        assert run_warn.evaluation_status == ComplianceRunStatus.COMPLETED_WITH_WARNINGS.value
        j_warn = json.loads((storage.root / run_warn.json_report_path).read_text(encoding="utf-8"))
        assert (
            j_warn["section_1_submission_overview"]["processing_completion_status"][
                "compliance_evaluation_status"
            ]
            == ComplianceRunStatus.COMPLETED_WITH_WARNINGS.value
        )
        pdf_warn_text = " ".join(
            p.extract_text() or "" for p in PdfReader(str(storage.root / run_warn.pdf_report_path)).pages
        )
        assert "Compliance: completed_with_warnings" in pdf_warn_text
        assert "generating_report" not in pdf_warn_text

        # Case C: PDF render failure downgrades clean run to completed_with_warnings in DB & JSON
        with patch(
            "app.processing.compliance.evaluator.render_compliance_report_pdf",
            side_effect=RuntimeError("simulated pdf failure"),
        ):
            run_pdf_fail = evaluator.evaluate_submission(db, sub_clean.id)
        assert run_pdf_fail.evaluation_status == ComplianceRunStatus.COMPLETED_WITH_WARNINGS.value
        assert run_pdf_fail.pdf_report_path is None
        j_pdf_fail = json.loads(
            (storage.root / run_pdf_fail.json_report_path).read_text(encoding="utf-8")
        )
        assert (
            j_pdf_fail["section_1_submission_overview"]["processing_completion_status"][
                "compliance_evaluation_status"
            ]
            == ComplianceRunStatus.COMPLETED_WITH_WARNINGS.value
        )

        # Case D: Unhandled evaluation error -> FAILED (never completed)
        with patch.object(
            evaluator.rule_registry,
            "evaluate_all",
            side_effect=RuntimeError("boom during evaluation"),
        ):
            run_failed = evaluator.evaluate_submission(db, sub_clean.id)
        assert run_failed.evaluation_status == ComplianceRunStatus.FAILED.value
        assert run_failed.overall_status == OverallComplianceStatus.EVALUATION_INCOMPLETE.value
    finally:
        db.close()


def test_temporary_iit_code_fallback_stage2_and_legacy_keys(tmp_path: Path) -> None:
    """
    Verify compliance evidence_mapper reads `stage2_temporary_iit_code` first when no
    Stage2Run row exists, while remaining backward-compatible with legacy `temporary_iit_code`.
    """
    db, storage = _make_session(tmp_path)
    try:
        comp = get_rules_registry().get_competition("design_marathon")
        settings = Settings(
            iit_code="47",
            temporary_iit_code="37",
            temporary_iit_code_competitions="design_marathon",
        )

        sub_new = Submission(
            id="sub_iit_stage2_key",
            competition_id="design_marathon",
            competition_name="Design Marathon",
            original_filename="dm1.zip",
            upload_mode=UploadMode.ZIP.value,
            status=SubmissionStatus.COMPLETED.value,
            original_storage_path="uploads/sub_iit_stage2_key/original",
            processed_storage_path="processed/sub_iit_stage2_key/stage1",
            metadata_json={"stage2_temporary_iit_code": "39"},
        )
        sub_legacy = Submission(
            id="sub_iit_legacy_key",
            competition_id="design_marathon",
            competition_name="Design Marathon",
            original_filename="dm2.zip",
            upload_mode=UploadMode.ZIP.value,
            status=SubmissionStatus.COMPLETED.value,
            original_storage_path="uploads/sub_iit_legacy_key/original",
            processed_storage_path="processed/sub_iit_legacy_key/stage1",
            metadata_json={"temporary_iit_code": "38"},
        )
        sub_both = Submission(
            id="sub_iit_both_keys",
            competition_id="design_marathon",
            competition_name="Design Marathon",
            original_filename="dm3.zip",
            upload_mode=UploadMode.ZIP.value,
            status=SubmissionStatus.COMPLETED.value,
            original_storage_path="uploads/sub_iit_both_keys/original",
            processed_storage_path="processed/sub_iit_both_keys/stage1",
            metadata_json={"stage2_temporary_iit_code": "41", "temporary_iit_code": "38"},
        )
        db.add_all([sub_new, sub_legacy, sub_both])
        db.commit()

        ctx_new = build_evaluation_context(db, sub_new, comp, storage=storage, settings=settings)
        assert ctx_new.iit_assignment.iit_code == "39"
        assert ctx_new.iit_assignment.is_temporary is True
        assert ctx_new.iit_assignment.source == "reused_temporary"

        ctx_legacy = build_evaluation_context(
            db, sub_legacy, comp, storage=storage, settings=settings
        )
        assert ctx_legacy.iit_assignment.iit_code == "38"
        assert ctx_legacy.iit_assignment.is_temporary is True
        assert ctx_legacy.iit_assignment.source == "reused_temporary"

        ctx_both = build_evaluation_context(db, sub_both, comp, storage=storage, settings=settings)
        assert ctx_both.iit_assignment.iit_code == "41"
        assert ctx_both.iit_assignment.is_temporary is True
    finally:
        db.close()


def test_copyseeker_matches_preserve_order_in_reports_and_do_not_trigger_violation(
    tmp_path: Path,
) -> None:
    """
    Verify Copyseeker MVP end-to-end through Stage 2 discovery -> ComplianceEvaluator -> JSON/PDF:
    - Unsafe URLs rejected; valid results preserved in exact Copyseeker original order (no re-ranking).
    - Exactly the first two valid results selected despite lacking confidence scores.
    - Consolidated JSON and PDF reports include source_page_url, page_title, and matching_image_urls
      in Copyseeker's original order without fabricating similarity/confidence scores.
    - Finding Copyseeker matches flags human review (MANUAL_REVIEW), NEVER an automatic violation
      or NON_COMPLIANT overall status.
    """
    import io
    import httpx
    from PIL import Image
    from app.processing.image_source_discovery import (
        CopyseekerReverseImageProvider,
        ImageSourceDiscoveryService,
    )

    db, storage = _make_session(tmp_path)
    try:
        sub = Submission(
            id="sub_cs_comp_01",
            competition_id="photoshop_battle",
            competition_name="Photoshop Battle",
            original_filename="psb_cs.zip",
            upload_mode=UploadMode.ZIP.value,
            status=SubmissionStatus.COMPLETED.value,
            original_storage_path="uploads/sub_cs_comp_01/original",
            processed_storage_path="processed/sub_cs_comp_01/stage1",
            total_files=1,
            uploaded_at=datetime(2026, 12, 12, 10, 0, tzinfo=timezone.utc),
        )
        db.add(sub)
        db.flush()

        f_img = SubmissionFile(
            id="fil_cs_img",
            submission_id=sub.id,
            original_path="47_PSB_final_artwork.jpg",
            original_filename="47_PSB_final_artwork.jpg",
            original_extension=".jpg",
            detected_format="jpeg",
            mime_type="image/jpeg",
            file_category="image",
            detection_status=DetectionStatus.EXTENSION_MATCHES.value,
            size_bytes=4096,
            sha256="e" * 64,
            deliverable_category="final_image",
            rule_policy_status="allowed",
            processing_status=FileProcessingOutcome.EXPLICITLY_PERMITTED.value,
            processed_filename="47_PSB_final_artwork.jpg",
            processed_format="jpeg",
        )
        f_psd = SubmissionFile(
            id="fil_cs_psd",
            submission_id=sub.id,
            original_path="47_PSB_source.psd",
            original_filename="47_PSB_source.psd",
            original_extension=".psd",
            detected_format="psd",
            mime_type="image/vnd.adobe.photoshop",
            file_category="source_design",
            detection_status=DetectionStatus.EXTENSION_MATCHES.value,
            size_bytes=8192,
            sha256="1" * 64,
            deliverable_category="original_psd",
            rule_policy_status="allowed",
            processing_status=FileProcessingOutcome.EXPLICITLY_PERMITTED.value,
            processed_filename="47_PSB_source.psd",
            processed_format="psd",
            metadata_json={"layer_count": 6, "text_layer_count": 0, "software_tags": ["Adobe Photoshop 2022"]},
        )
        f_pdf = SubmissionFile(
            id="fil_cs_pdf",
            submission_id=sub.id,
            original_path="47_PSB_writeup.pdf",
            original_filename="47_PSB_writeup.pdf",
            original_extension=".pdf",
            detected_format="pdf",
            mime_type="application/pdf",
            file_category="document",
            detection_status=DetectionStatus.EXTENSION_MATCHES.value,
            size_bytes=2048,
            sha256="2" * 64,
            deliverable_category="write_up_pdf",
            rule_policy_status="allowed",
            processing_status=FileProcessingOutcome.EXPLICITLY_PERMITTED.value,
            processed_filename="47_PSB_writeup.pdf",
            processed_format="pdf",
            metadata_json={"word_count": 80, "page_count": 1},
        )
        ss_files = [
            SubmissionFile(
                id=f"fil_cs_ss_{idx}",
                submission_id=sub.id,
                original_path=f"screenshots/47_PSB_ss_{idx:02d}.png",
                original_filename=f"47_PSB_ss_{idx:02d}.png",
                original_extension=".png",
                detected_format="png",
                mime_type="image/png",
                file_category="image",
                detection_status=DetectionStatus.EXTENSION_MATCHES.value,
                size_bytes=1024,
                sha256=f"{idx:02d}" * 32,
                deliverable_category="progress_screenshots",
                rule_policy_status="unspecified",
                processing_status=FileProcessingOutcome.UNSPECIFIED.value,
                processed_filename=f"47_PSB_ss_{idx:02d}.png",
                processed_format="png",
            )
            for idx in range(1, 13)
        ]
        db.add_all([f_img, f_psd, f_pdf, *ss_files])
        db.flush()

        s2 = Stage2Run(
            id="s2_cs_01",
            submission_id=sub.id,
            run_number=1,
            status=Stage2Status.COMPLETED.value,
            competition_id=sub.competition_id,
            event_code="PSB",
            iit_code="47",
            is_temporary_iit_code=False,
            total_files_inspected=15,
            already_compliant_files=15,
            renamed_files=0,
            failed_renames=0,
            total_images_discovered=1,
        )
        db.add(s2)
        db.flush()

        db.add_all(
            [
                FileRenameOperation(
                    submission_id=sub.id,
                    stage2_run_id=s2.id,
                    file_id=sf_item.id,
                    competition_id=sub.competition_id,
                    event_code="PSB",
                    iit_code="47",
                    is_temporary_iit_code=False,
                    original_path=sf_item.original_path,
                    original_filename=sf_item.original_filename,
                    expected_prefix="47_PSB_",
                    final_path=sf_item.original_path,
                    final_filename=sf_item.original_filename,
                    status=RenameStatus.ALREADY_COMPLIANT.value,
                    was_already_compliant=True,
                    rename_occurred=False,
                )
                for sf_item in [f_img, f_psd, f_pdf, *ss_files]
            ]
        )

        # Write a real PNG on disk for Copyseeker adapter to read
        ext_rel = "processed/sub_cs_comp_01/extracted/final_artwork.png"
        ext_abs = storage.root / ext_rel
        ext_abs.parent.mkdir(parents=True, exist_ok=True)
        buf = io.BytesIO()
        Image.new("RGB", (64, 64), (80, 120, 200)).save(buf, format="PNG")
        ext_abs.write_bytes(buf.getvalue())

        ext_img = ExtractedImage(
            id="img_cs_01",
            submission_id=sub.id,
            stage2_run_id=s2.id,
            parent_file_id=f_img.id,
            parent_original_path=f_img.original_path,
            image_location="standalone",
            extraction_method="standalone_image",
            is_standalone=True,
            assessable=True,
            mime_type="image/png",
            extracted_storage_path=ext_rel,
        )
        db.add(ext_img)
        db.flush()

        unsafe_url = "http://127.0.0.1/internal-secret"
        url_first = "https://first-original.example.org/post/alpha"
        title_first = "Alpha Original Skyline Entry"
        img_first_a = "https://cdn.first-original.example.org/alpha-full.jpg"
        img_first_b = "https://cdn.first-original.example.org/alpha-alt.jpg"

        url_second = "https://second-original.example.net/gallery/beta"
        title_second = "Beta Nightscape Showcase"
        img_second = "https://cdn.second-original.example.net/beta.png"

        url_third_excluded = "https://third-higher-rank.example.com/must-not-appear"

        # Notice: Copyseeker returns url_first (rank 1000001) BEFORE url_second (rank 45000)
        # BEFORE url_third_excluded (rank 5). Original order MUST be preserved!
        mock_payload = {
            "pages": [
                {
                    "url": unsafe_url,
                    "title": "Unsafe Local URL",
                    "matchingImages": ["https://cdn.example.com/ignored.jpg"],
                    "rank": 1,
                },
                {
                    "url": url_first,
                    "title": title_first,
                    "matchingImages": [img_first_a, img_first_b],
                    "rank": 1000001,
                },
                {
                    "url": url_second,
                    "title": title_second,
                    "matchingImages": [img_second],
                    "rank": 45000,
                },
                {
                    "url": url_third_excluded,
                    "title": "Third Match Exceeds Limit",
                    "matchingImages": ["https://cdn.third.example.com/third.jpg"],
                    "rank": 5,
                },
            ]
        }

        settings = Settings(
            reverse_image_search_provider="copyseeker",
            copyseeker_api_key="test-copyseeker-key",
            reverse_image_search_high_confidence_threshold=0.99,
            reverse_image_search_max_primary_matches=2,
            reverse_image_search_rate_limit_rps=100.0,
            reverse_image_search_max_retries=0,
        )
        provider = CopyseekerReverseImageProvider(
            settings,
            http_client=httpx.Client(
                transport=httpx.MockTransport(lambda _req: httpx.Response(200, json=mock_payload))
            ),
        )
        discovery = ImageSourceDiscoveryService(storage=storage, settings=settings, provider=provider)
        discovery.run_for_stage2(db, stage2_run=s2, extracted_images=[ext_img])

        s5 = Stage5Run(
            id="s5_cs_01",
            submission_id=sub.id,
            stage2_run_id=s2.id,
            run_number=1,
            status=Stage5RunStatus.COMPLETED.value,
            total_files=1,
            processed_files=1,
            assessed_files=1,
            red_flag_files=0,
            red_flag_threshold=70.0,
        )
        db.add(s5)
        db.flush()
        db.add(
            AIAssessmentRun(
                id="air_cs_img",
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
                overall_score=12.0,
                score_type="heuristic_composite_indicator",
                is_calibrated_probability=False,
                classification=ScoreClassification.LOW_INDICATION.value,
                red_flag=False,
                evidence_sufficiency=AssessmentStatus.ASSESSED.value,
            )
        )
        db.commit()

        evaluator = ComplianceEvaluator(
            storage=storage,
            rules_registry=get_rules_registry(),
            settings=settings,
        )
        run = evaluator.evaluate_submission(db, sub.id)

        # Compliance check: finding Copyseeker matches MUST NOT automatically cause a violation
        # or mark the submission non-compliant.
        assert run.confirmed_violations == 0
        assert run.overall_status != OverallComplianceStatus.NON_COMPLIANT.value

        jdoc = json.loads((storage.root / run.json_report_path).read_text(encoding="utf-8"))
        rules_by_id = {r["rule_id"]: r for r in jdoc["section_4_rule_by_rule_compliance"]}
        for rid in ("photoshop_battle.external_asset_definition", "photoshop_battle.plagiarism"):
            if rid in rules_by_id:
                assert rules_by_id[rid]["compliance_status"] == RuleComplianceStatus.MANUAL_REVIEW.value
                assert rules_by_id[rid]["requires_human_review"] is True

        # JSON Section 3 preserves Copyseeker's exact original order and fields without confidence scores
        img_entry = next(
            item
            for item in jdoc["section_3_deliverable_and_file_validation"]
            if item["file_id"] == f_img.id
        )
        s3_sources = img_entry["stage2_image_sources"]
        assert s3_sources["search_provider"] == "copyseeker"
        assert s3_sources["primary_matches_count"] == 2
        assert s3_sources["source_page_urls"] == [url_first, url_second]
        matches = s3_sources["primary_source_matches"]
        assert len(matches) == 2
        assert [m["source_page_url"] for m in matches] == [url_first, url_second]
        assert matches[0]["page_title"] == title_first
        assert matches[0]["matching_image_urls"] == [img_first_a, img_first_b]
        assert matches[0]["similarity_score"] is None
        assert matches[1]["page_title"] == title_second
        assert matches[1]["matching_image_urls"] == [img_second]
        assert matches[1]["similarity_score"] is None
        assert url_third_excluded not in s3_sources["source_page_urls"]
        assert unsafe_url not in s3_sources["source_page_urls"]

        # PDF includes source URLs, titles, and matching image URLs in original order (no similarity score)
        pdf_reader = PdfReader(str(storage.root / run.pdf_report_path))
        pdf_text = " ".join(p.extract_text() or "" for p in pdf_reader.pages)
        pdf_uris = _extract_pdf_link_uris(pdf_reader)
        assert url_first in pdf_text
        assert url_second in pdf_text
        assert pdf_text.index(url_first) < pdf_text.index(url_second)
        assert title_first in pdf_text
        assert title_second in pdf_text
        assert img_first_a in pdf_uris
        assert img_first_b in pdf_uris
        assert img_second in pdf_uris
        assert url_first in pdf_uris
        assert url_second in pdf_uris
        assert url_third_excluded not in pdf_text
        assert url_third_excluded not in pdf_uris
        assert unsafe_url not in pdf_text
        assert "(similarity" not in pdf_text
    finally:
        db.close()


def test_copyseeker_zero_matches_reported_cleanly_in_json_and_pdf(tmp_path: Path) -> None:
    import io
    import httpx
    from PIL import Image
    from app.processing.image_source_discovery import (
        CopyseekerReverseImageProvider,
        ImageSourceDiscoveryService,
    )

    db, storage = _make_session(tmp_path)
    try:
        sub = Submission(
            id="sub_cs_zero_01",
            competition_id="photoshop_battle",
            competition_name="Photoshop Battle",
            original_filename="psb_zero.zip",
            upload_mode=UploadMode.ZIP.value,
            status=SubmissionStatus.COMPLETED.value,
            original_storage_path="uploads/sub_cs_zero_01/original",
            processed_storage_path="processed/sub_cs_zero_01/stage1",
            total_files=1,
            uploaded_at=datetime(2026, 12, 12, 11, 0, tzinfo=timezone.utc),
        )
        db.add(sub)
        db.flush()

        f_img = SubmissionFile(
            id="fil_cs_zero",
            submission_id=sub.id,
            original_path="original_art.png",
            original_filename="original_art.png",
            original_extension=".png",
            detected_format="png",
            mime_type="image/png",
            file_category="image",
            detection_status=DetectionStatus.EXTENSION_MATCHES.value,
            size_bytes=2048,
            sha256="f" * 64,
            deliverable_category="final_image",
            rule_policy_status="allowed",
            processing_status=FileProcessingOutcome.EXPLICITLY_PERMITTED.value,
            processed_filename="original_art.png",
            processed_format="png",
        )
        db.add(f_img)
        db.flush()

        s2 = Stage2Run(
            id="s2_cs_zero",
            submission_id=sub.id,
            run_number=1,
            status=Stage2Status.COMPLETED.value,
            competition_id=sub.competition_id,
            event_code="PSB",
            iit_code="47",
            is_temporary_iit_code=False,
            total_files_inspected=1,
            renamed_files=1,
            total_images_discovered=1,
        )
        db.add(s2)
        db.flush()

        ext_rel = "processed/sub_cs_zero_01/extracted/original_art.png"
        ext_abs = storage.root / ext_rel
        ext_abs.parent.mkdir(parents=True, exist_ok=True)
        buf = io.BytesIO()
        Image.new("RGB", (64, 64), (20, 40, 60)).save(buf, format="PNG")
        ext_abs.write_bytes(buf.getvalue())

        ext_img = ExtractedImage(
            id="img_cs_zero",
            submission_id=sub.id,
            stage2_run_id=s2.id,
            parent_file_id=f_img.id,
            parent_original_path=f_img.original_path,
            image_location="standalone",
            extraction_method="standalone_image",
            is_standalone=True,
            assessable=True,
            mime_type="image/png",
            extracted_storage_path=ext_rel,
        )
        db.add(ext_img)
        db.flush()

        settings = Settings(
            reverse_image_search_provider="copyseeker",
            copyseeker_api_key="test-copyseeker-key",
            reverse_image_search_rate_limit_rps=100.0,
            reverse_image_search_max_retries=0,
        )
        provider = CopyseekerReverseImageProvider(
            settings,
            http_client=httpx.Client(
                transport=httpx.MockTransport(lambda _req: httpx.Response(200, json={"pages": []}))
            ),
        )
        ImageSourceDiscoveryService(storage=storage, settings=settings, provider=provider).run_for_stage2(
            db, stage2_run=s2, extracted_images=[ext_img]
        )
        db.commit()

        evaluator = ComplianceEvaluator(
            storage=storage,
            rules_registry=get_rules_registry(),
            settings=settings,
        )
        run = evaluator.evaluate_submission(db, sub.id)
        jdoc = json.loads((storage.root / run.json_report_path).read_text(encoding="utf-8"))
        s3_sources = jdoc["section_3_deliverable_and_file_validation"][0]["stage2_image_sources"]
        assert s3_sources["primary_matches_count"] == 0
        assert s3_sources["primary_source_matches"] == []
        assert s3_sources["source_page_urls"] == []
        assert s3_sources["no_matches_found"] is True

        pdf_reader = PdfReader(str(storage.root / run.pdf_report_path))
        pdf_text = " ".join(p.extract_text() or "" for p in pdf_reader.pages)
        assert "No matches found" in pdf_text
    finally:
        db.close()
