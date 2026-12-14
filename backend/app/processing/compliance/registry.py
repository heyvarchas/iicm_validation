from datetime import datetime, timezone, timedelta
import re
from typing import Any

from app.models.compliance import (
    FindingSeverity,
    RuleApplicability,
    RuleComplianceStatus,
)
from app.models.evidence import EvidenceVerificationStatus
from app.models.stage2 import ImageSearchStatus, RenameStatus
from app.models.stage5 import AssessmentStatus
from app.models.submission import FileProcessingOutcome
from app.processing.compliance.base import (
    ALL_3D_EXTENSIONS,
    DESIGN_SOURCE_EXTENSIONS,
    EvaluationContext,
    EvidenceItemDraft,
    FileEvidenceSummary,
    RuleEvaluationDraft,
    utc_now,
)
from app.processing.compliance.penalty_evaluator import evaluate_penalty_reference
from app.processing.compliance.rule_applicability import determine_rule_applicability
from app.rules.models import CompetitionRule, RuleCategory, RuleStatus

_IST = timezone(timedelta(hours=5, minutes=30))
_PHOTOSHOP_YEAR_RE = re.compile(r"photoshop[^0-9]{0,20}(20\d{2})", re.IGNORECASE)
_PHOTOSHOP_CC_VER_RE = re.compile(r"photoshop[^0-9]{0,12}(\d{2})\.(\d+)", re.IGNORECASE)
_TABLET_APP_TOKENS = ("procreate", "ipad", "ipados", "infinite painter", "ibispaint", "android")


def _unique_preserve(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        if item and item not in seen:
            seen.add(item)
            out.append(item)
    return out


def _make_draft(
    rule: CompetitionRule,
    context: EvaluationContext,
    *,
    applicability: RuleApplicability,
    applicability_reason: str,
    status: RuleComplianceStatus,
    severity: FindingSeverity,
    explanation: str,
    requires_human_review: bool,
    evidence_items: list[EvidenceItemDraft],
    manual_review_action: str | None = None,
    observed_numeric_excess: float | None = None,
    penalty_condition_override: str | None = None,
) -> RuleEvaluationDraft:
    # Enforce traceability: every finding must carry at least one traceable evidence item
    final_evidence = list(evidence_items)

    # Attach any manual evaluator evidence explicitly tagged for this rule
    for manual_ev in context.organizer_evidence.manual_evidence:
        meta = manual_ev.metadata_json if isinstance(manual_ev.metadata_json, dict) else {}
        target_ids = meta.get("target_rule_ids") or []
        if rule.rule_id in target_ids:
            final_evidence.append(
                EvidenceItemDraft(
                    source_stage="organizer_evidence",
                    source_filename=manual_ev.original_filename,
                    evidence_type="manual_evaluator_evidence",
                    evidence_description=(
                        f"Manual evaluator evidence '{manual_ev.original_filename}' "
                        f"(id={manual_ev.id}, status={manual_ev.verification_status})"
                        + (f": {manual_ev.evaluator_notes}" if manual_ev.evaluator_notes else ".")
                    ),
                    technical_details={
                        "organizer_evidence_id": manual_ev.id,
                        "evidence_category": manual_ev.evidence_category,
                        "verification_status": manual_ev.verification_status,
                        "sha256": manual_ev.sha256,
                        "source_platform": manual_ev.source_platform,
                        "imported_at": manual_ev.imported_at.isoformat() if manual_ev.imported_at else None,
                    },
                    rulebook_page=rule.provenance.page,
                )
            )

    if not final_evidence:
        final_evidence.append(
            EvidenceItemDraft(
                source_stage="rulebook",
                evidence_type="rulebook_reference",
                evidence_description=(
                    f"Evaluated against rulebook page {rule.provenance.page} "
                    f"(Rule {rule.provenance.rule_number or rule.rule_id}); no automated file "
                    "artefacts established a deterministic result."
                ),
                rulebook_page=rule.provenance.page,
            )
        )

    # Hard guard: ambiguous or requires_manual_review rulebook definitions NEVER become VIOLATION
    is_ambiguous = bool(
        rule.ambiguity_flag
        or rule.status in (RuleStatus.AMBIGUOUS, RuleStatus.REQUIRES_MANUAL_REVIEW)
    )
    if is_ambiguous and status == RuleComplianceStatus.VIOLATION:
        status = RuleComplianceStatus.MANUAL_REVIEW
        requires_human_review = True

    related_file_ids = _unique_preserve(
        [ev.source_file_id for ev in final_evidence if ev.source_file_id]
    )
    related_stages = _unique_preserve([ev.source_stage for ev in final_evidence])

    penalty = evaluate_penalty_reference(
        context.competition,
        rule,
        status,
        observed_numeric_excess=observed_numeric_excess,
        condition_override=penalty_condition_override,
    )

    ambiguity_notes = rule.ambiguity_reason
    if is_ambiguous and not ambiguity_notes:
        ambiguity_notes = (
            "Rulebook wording is classified as ambiguous or requires manual review in the "
            "centralized rules registry."
        )

    return RuleEvaluationDraft(
        rule_id=rule.rule_id,
        competition_id=context.competition.competition_id,
        rule_title=rule.title,
        rule_category=rule.category.value,
        rule_policy_status=rule.status.value,
        rulebook_page=rule.provenance.page,
        rule_number=rule.provenance.rule_number,
        original_wording=rule.provenance.original_text,
        interpretation=rule.provenance.structured_interpretation,
        applicability=applicability,
        applicability_reason=applicability_reason,
        compliance_status=status,
        severity=severity,
        explanation=explanation,
        requires_human_review=requires_human_review,
        manual_review_action=manual_review_action,
        is_ambiguous=is_ambiguous,
        ambiguity_notes=ambiguity_notes,
        conflicting_rule_ids=list(rule.conflicting_rule_ids or []),
        evidence_items=final_evidence,
        related_file_ids=related_file_ids,
        related_stages=related_stages,
        penalty=penalty,
        evaluated_at=utc_now(),
    )


def _find_files_by_deliverable(
    context: EvaluationContext, *deliverable_ids: str
) -> list[FileEvidenceSummary]:
    targets = set(deliverable_ids)
    return [f for f in context.files if f.file.deliverable_category in targets]


def _find_screenshot_files(context: EvaluationContext) -> list[FileEvidenceSummary]:
    results: list[FileEvidenceSummary] = []
    for f in context.files:
        dc = f.file.deliverable_category.lower()
        path_l = f.file.original_path.lower()
        if (
            "screenshot" in dc
            or "stage" in dc
            or (
                f.file.file_category == "image"
                and any(
                    tok in path_l
                    for tok in ("screenshot", "stage", "wip", "progress", "daily", "laptop")
                )
            )
        ):
            results.append(f)
    return results


def _find_3d_model_files(context: EvaluationContext) -> list[FileEvidenceSummary]:
    return [
        f
        for f in context.files
        if f.file.file_category == "model_3d"
        or f.file.original_extension.lower() in ALL_3D_EXTENSIONS
        or f.file.deliverable_category == "raw_3d_model"
        or f.three_d_is_unsupported_proprietary
    ]


def _find_source_design_files(context: EvaluationContext) -> list[FileEvidenceSummary]:
    return [
        f
        for f in context.files
        if f.file.file_category == "source_design"
        or f.file.original_extension.lower() in DESIGN_SOURCE_EXTENSIONS
        or f.file.deliverable_category in ("original_psd", "original_software_file")
    ]


def _find_jpeg_files(context: EvaluationContext) -> list[FileEvidenceSummary]:
    return [
        f
        for f in context.files
        if f.effective_format == "jpeg"
        or f.final_extension in (".jpeg", ".jpg")
        or f.file.original_extension.lower() in (".jpeg", ".jpg")
    ]


def _find_mp4_files(context: EvaluationContext) -> list[FileEvidenceSummary]:
    return [
        f
        for f in context.files
        if f.effective_format == "mp4"
        or f.final_extension == ".mp4"
        or f.file.original_extension.lower() == ".mp4"
    ]


def _find_pdf_writeup_files(context: EvaluationContext) -> list[FileEvidenceSummary]:
    pdfs = [
        f
        for f in context.files
        if f.effective_format == "pdf"
        or f.final_extension == ".pdf"
        or f.file.deliverable_category == "write_up_pdf"
    ]
    return pdfs


def _parse_rulebook_deadline_ist(deadline_text: str | None) -> datetime | None:
    """Parse explicit rulebook IST deadlines (handling PDF's printed '24nd')."""
    if not deadline_text:
        return None
    cleaned = re.sub(r"(\d+)(st|nd|rd|th)", r"\1", deadline_text)
    m = re.search(
        r"(\d{1,2}):(\d{2})\s*(am|pm)\s*IST,\s*([A-Za-z]+)\s+(\d{1,2}),\s*(\d{4})",
        cleaned,
        re.IGNORECASE,
    )
    if not m:
        return None
    hour, minute, ampm, month_name, day, year = m.groups()
    try:
        dt_naive = datetime.strptime(
            f"{year}-{month_name}-{day} {hour}:{minute} {ampm.upper()}",
            "%Y-%B-%d %I:%M %p",
        )
        return dt_naive.replace(tzinfo=_IST)
    except ValueError:
        return None


def _collect_stage5_ai_evidence(
    context: EvaluationContext, rule: CompetitionRule
) -> tuple[
    list[FileEvidenceSummary],
    list[FileEvidenceSummary],
    list[FileEvidenceSummary],
    list[FileEvidenceSummary],
    list[EvidenceItemDraft],
]:
    """Classify Stage 5 file results into red-flag, elevated, unassessable/failed, and low/limited."""
    red_flags: list[FileEvidenceSummary] = []
    elevated: list[FileEvidenceSummary] = []
    unverified: list[FileEvidenceSummary] = []
    low_or_limited: list[FileEvidenceSummary] = []
    evidence: list[EvidenceItemDraft] = []

    for f in context.files:
        ar = f.ai_run
        if ar is None:
            unverified.append(f)
            continue

        is_red = bool(
            ar.red_flag
            or (
                ar.overall_score is not None
                and ar.overall_score > context.red_flag_threshold
            )
        )
        if is_red:
            red_flags.append(f)
            score_val = ar.overall_score or 0.0
            evidence.append(
                EvidenceItemDraft(
                    source_stage="stage5",
                    source_file_id=f.file.id,
                    source_filename=f.final_filename,
                    evidence_type="ai_red_flag_indicator",
                    evidence_description=(
                        f"Stage 5 ({ar.engine_used}) reported an uncalibrated AI-generation "
                        f"indicator score of {score_val:.1f}% (threshold >{context.red_flag_threshold:.0f}%) "
                        f"for '{f.final_filename}'. Not proof of AI generation; requires human review."
                    ),
                    technical_details={
                        "overall_score": ar.overall_score,
                        "score_type": ar.score_type,
                        "classification": ar.classification,
                        "is_calibrated_probability": ar.is_calibrated_probability,
                        "engine_used": ar.engine_used,
                        "red_flag": True,
                    },
                    rulebook_page=rule.provenance.page,
                )
            )
            # Propagate granular Stage 5 evidence items with timestamps / page refs
            for aev in f.ai_evidence[:5]:
                evidence.append(
                    EvidenceItemDraft(
                        source_stage="stage5",
                        source_file_id=f.file.id,
                        source_filename=f.final_filename,
                        evidence_type=f"stage5_{aev.evidence_type}",
                        evidence_description=aev.evidence_description,
                        technical_details={
                            "severity": aev.severity,
                            "file_location": aev.file_location,
                            **(aev.technical_details_json or {}),
                        },
                        document_page=aev.document_page,
                        video_timestamp_seconds=aev.video_timestamp_seconds,
                        rulebook_page=rule.provenance.page,
                    )
                )
        elif ar.assessment_status in (
            AssessmentStatus.NOT_ASSESSABLE.value,
            AssessmentStatus.ASSESSMENT_FAILED.value,
            AssessmentStatus.INSUFFICIENT_EVIDENCE.value,
        ):
            unverified.append(f)
            evidence.append(
                EvidenceItemDraft(
                    source_stage="stage5",
                    source_file_id=f.file.id,
                    source_filename=f.final_filename,
                    evidence_type=f"ai_assessment_{ar.assessment_status}",
                    evidence_description=(
                        f"File '{f.final_filename}' returned Stage 5 status '{ar.assessment_status}': "
                        f"{ar.sufficiency_reason or ar.summary_message}"
                    ),
                    technical_details={
                        "assessment_status": ar.assessment_status,
                        "engine_used": ar.engine_used,
                        "error_message": ar.error_message,
                    },
                    rulebook_page=rule.provenance.page,
                )
            )
        elif ar.overall_score is not None and ar.overall_score > 50.0:
            elevated.append(f)
            evidence.append(
                EvidenceItemDraft(
                    source_stage="stage5",
                    source_file_id=f.file.id,
                    source_filename=f.final_filename,
                    evidence_type="ai_elevated_indicator",
                    evidence_description=(
                        f"File '{f.final_filename}' recorded an elevated (non-red-flag) AI-generation "
                        f"indicator score of {ar.overall_score:.1f}% ({ar.classification})."
                    ),
                    technical_details={
                        "overall_score": ar.overall_score,
                        "classification": ar.classification,
                        "engine_used": ar.engine_used,
                    },
                    rulebook_page=rule.provenance.page,
                )
            )
        else:
            low_or_limited.append(f)
            evidence.append(
                EvidenceItemDraft(
                    source_stage="stage5",
                    source_file_id=f.file.id,
                    source_filename=f.final_filename,
                    evidence_type="ai_low_or_limited_indicator",
                    evidence_description=(
                        f"File '{f.final_filename}' recorded Stage 5 AI indicator score "
                        f"{f'{ar.overall_score:.1f}%' if ar.overall_score is not None else 'N/A'} "
                        f"({ar.classification or ar.assessment_status}); no red flag triggered."
                    ),
                    technical_details={
                        "overall_score": ar.overall_score,
                        "classification": ar.classification,
                        "engine_used": ar.engine_used,
                    },
                    rulebook_page=rule.provenance.page,
                )
            )

    return red_flags, elevated, unverified, low_or_limited, evidence


def _evaluate_ai_policy_rule(
    rule: CompetitionRule,
    context: EvaluationContext,
    applicability: RuleApplicability,
    applicability_reason: str,
) -> RuleEvaluationDraft:
    """
    Evaluate rules prohibiting AI-generated / Generative Fill content using Stage 5 results.

    CRITICAL NON-NEGOTIABLE RULES:
    - Stage 5 score > 70% creates an AI-generation red flag -> `potential_violation` (NEVER `violation`).
    - Low AI scores NEVER prove human creation -> route to `manual_review` with clear framing.
    - Missing/failed Stage 5 -> `not_verifiable`.
    """
    if not context.stage5_available and not any(f.ai_run is not None for f in context.files):
        return _make_draft(
            rule,
            context,
            applicability=applicability,
            applicability_reason=applicability_reason,
            status=RuleComplianceStatus.NOT_VERIFIABLE,
            severity=FindingSeverity.MEDIUM,
            explanation=(
                "Stage 5 multimodal AI-generation assessment results are not available for this "
                "submission; AI-policy compliance cannot be assessed automatically and requires human review."
            ),
            requires_human_review=True,
            manual_review_action=(
                "Run Stage 5 AI assessment or manually inspect submitted project files, layers, "
                "and progress screenshots for signs of generative AI use."
            ),
            evidence_items=[
                EvidenceItemDraft(
                    source_stage="stage5",
                    evidence_type="missing_stage5_results",
                    evidence_description=(
                        "No completed Stage 5 AI-generation assessment run was found for this submission."
                    ),
                    rulebook_page=rule.provenance.page,
                )
            ],
        )

    red_flags, elevated, unverified, low_or_limited, evidence = _collect_stage5_ai_evidence(
        context, rule
    )

    extra_ambig_note = ""
    if rule.ambiguity_flag and rule.ambiguity_reason:
        extra_ambig_note = f" Note on rulebook ambiguity: {rule.ambiguity_reason}"

    if red_flags:
        top_file = max(
            red_flags,
            key=lambda item: float(item.ai_run.overall_score or 0.0) if item.ai_run else 0.0,
        )
        top_score = float(top_file.ai_run.overall_score or 0.0) if top_file.ai_run else 0.0
        score_str = f"{top_score:.0f}%" if abs(top_score - round(top_score)) < 0.05 else f"{top_score:.1f}%"
        affected_names = ", ".join(f.final_filename for f in red_flags[:5])
        explanation = (
            f"Potential AI-generation concern: the automated forensic assessment produced a high "
            f"AI-generation indicator score of {score_str} on '{top_file.final_filename}'"
            + (f" ({len(red_flags)} flagged file(s): {affected_names})" if len(red_flags) > 1 else "")
            + ". This is not proof of AI generation. Human review is required to determine whether "
            f"the competition rule has been violated.{extra_ambig_note}"
        )
        return _make_draft(
            rule,
            context,
            applicability=applicability,
            applicability_reason=applicability_reason,
            status=RuleComplianceStatus.POTENTIAL_VIOLATION,
            severity=FindingSeverity.HIGH,
            explanation=explanation,
            requires_human_review=True,
            manual_review_action=(
                f"Inspect flagged file(s) ({affected_names}), their Stage 5 forensic evidence, "
                "original editable source layers/geometry, and progress screenshots to make a final "
                "human determination on AI usage."
            ),
            evidence_items=evidence,
        )

    if elevated or unverified:
        parts: list[str] = []
        if elevated:
            parts.append(
                f"{len(elevated)} file(s) had elevated (50–70%, non-red-flag) AI indicators"
            )
        if unverified:
            parts.append(
                f"{len(unverified)} file(s) were not assessable, had insufficient evidence, or failed Stage 5 assessment"
            )
        explanation = (
            f"No Stage 5 red flag (>{context.red_flag_threshold:.0f}%) was triggered, however "
            f"{'; '.join(parts)}. Neither low scores nor unassessable files establish compliance "
            f"with the AI prohibition; human review is required.{extra_ambig_note}"
        )
        return _make_draft(
            rule,
            context,
            applicability=applicability,
            applicability_reason=applicability_reason,
            status=RuleComplianceStatus.MANUAL_REVIEW,
            severity=FindingSeverity.MEDIUM if elevated else FindingSeverity.LOW,
            explanation=explanation,
            requires_human_review=True,
            manual_review_action=(
                "Review Stage 5 metrics/limitations and inspect editable source files and progress "
                "screenshots to confirm human authorship."
            ),
            evidence_items=evidence,
        )

    return _make_draft(
        rule,
        context,
        applicability=applicability,
        applicability_reason=applicability_reason,
        status=RuleComplianceStatus.MANUAL_REVIEW,
        severity=FindingSeverity.INFO,
        explanation=(
            f"Automated Stage 5 assessment evaluated {len(low_or_limited)} file(s) with low or "
            f"limited AI-generation indicators (all <=50%, zero red flags above "
            f"{context.red_flag_threshold:.0f}%). Because a low AI indicator score does not prove "
            f"that content is human-created, human review remains required for final confirmation."
            f"{extra_ambig_note}"
        ),
        requires_human_review=True,
        manual_review_action=(
            "Confirm original authorship via project source files and progress screenshots; no "
            "automated AI red flags were observed."
        ),
        evidence_items=evidence,
    )


def _collect_stage2_image_source_evidence(
    context: EvaluationContext, rule: CompetitionRule
) -> tuple[
    list[tuple[FileEvidenceSummary, Any, Any, Any]],
    list[tuple[FileEvidenceSummary, Any, Any, Any]],
    bool,
    bool,
    list[EvidenceItemDraft],
]:
    """
    Collect Stage 2 reverse-image-search evidence across all files.
    Returns (high_conf_matches, other_matches, any_searched, provider_unavailable, evidence_items).
    """
    high_conf: list[tuple[FileEvidenceSummary, Any, Any, Any]] = []
    other_matches: list[tuple[FileEvidenceSummary, Any, Any, Any]] = []
    evidence: list[EvidenceItemDraft] = []
    any_searched = False
    provider_unavailable = False

    if context.stage2_run is None:
        return [], [], False, True, []

    if not context.stage2_run.provider_configured:
        provider_unavailable = True
        evidence.append(
            EvidenceItemDraft(
                source_stage="stage2",
                evidence_type="reverse_image_search_unconfigured",
                evidence_description=(
                    f"Stage 2 reverse-image search provider ('{context.stage2_run.search_provider}') "
                    "was not configured; online source discovery could not be performed."
                ),
                technical_details={
                    "search_provider": context.stage2_run.search_provider,
                    "provider_configured": False,
                    "provider_status_message": context.stage2_run.provider_status_message,
                },
                rulebook_page=rule.provenance.page,
            )
        )

    for f in context.files:
        for job in f.search_jobs:
            if job.search_status in (
                ImageSearchStatus.MATCHES_FOUND.value,
                ImageSearchStatus.NO_RELIABLE_MATCH.value,
                ImageSearchStatus.REUSED_FROM_DUPLICATE.value,
            ):
                any_searched = True
            elif job.search_status in (
                ImageSearchStatus.PROVIDER_NOT_CONFIGURED.value,
                ImageSearchStatus.PROVIDER_TIMEOUT.value,
                ImageSearchStatus.PROVIDER_RATE_LIMITED.value,
                ImageSearchStatus.PROVIDER_UNAVAILABLE.value,
                ImageSearchStatus.PROVIDER_ERROR.value,
            ):
                provider_unavailable = True

        for img, job, cand in f.high_confidence_matches:
            high_conf.append((f, img, job, cand))
            ev_json = cand.evidence_json or {}
            is_unscored = (
                job.search_provider == "copyseeker"
                or ev_json.get("confidence_applicable") is False
            )
            matching_image_urls = list(
                ev_json.get("matching_images")
                or ([cand.matched_image_url] if cand.matched_image_url else [])
            )
            if is_unscored:
                title_part = f" ('{cand.page_title}')" if cand.page_title else ""
                evidence.append(
                    EvidenceItemDraft(
                        source_stage="stage2",
                        source_file_id=f.file.id,
                        source_filename=f.final_filename,
                        evidence_type="reverse_image_source_match",
                        evidence_description=(
                            f"Copyseeker reverse-image search matched image "
                            f"({img.image_location or 'standalone'}) in '{f.final_filename}' to "
                            f"{cand.source_page_url}{title_part} (original provider order "
                            f"#{cand.rank}; no confidence score supplied). Online match is "
                            "evidence for human review only — not automatic proof of plagiarism "
                            "or a rule violation."
                        ),
                        technical_details={
                            "search_provider": job.search_provider,
                            "extracted_image_id": img.id,
                            "image_location": img.image_location,
                            "rank": cand.rank,
                            "source_page_url": cand.source_page_url,
                            "page_title": cand.page_title,
                            "matched_image_url": cand.matched_image_url,
                            "matching_image_urls": matching_image_urls,
                            "domain": cand.domain,
                            "copyseeker_site_rank": ev_json.get("copyseeker_site_rank"),
                            "similarity_score": None,
                            "confidence_applicable": False,
                            "confidence_classification": cand.confidence_classification,
                            "match_type": cand.match_type,
                        },
                        rulebook_page=rule.provenance.page,
                    )
                )
            else:
                evidence.append(
                    EvidenceItemDraft(
                        source_stage="stage2",
                        source_file_id=f.file.id,
                        source_filename=f.final_filename,
                        evidence_type="reverse_image_high_confidence_match",
                        evidence_description=(
                            f"Reverse-image search matched image ({img.image_location or 'standalone'}) "
                            f"in '{f.final_filename}' to {cand.domain or cand.source_page_url} "
                            f"(similarity {cand.similarity_score:.2f}, match_type={cand.match_type}). "
                            "Online match is supporting evidence only — not automatic proof of a violation."
                        ),
                        technical_details={
                            "search_provider": job.search_provider,
                            "extracted_image_id": img.id,
                            "image_location": img.image_location,
                            "rank": cand.rank,
                            "source_page_url": cand.source_page_url,
                            "matched_image_url": cand.matched_image_url,
                            "matching_image_urls": matching_image_urls,
                            "domain": cand.domain,
                            "page_title": cand.page_title,
                            "similarity_score": cand.similarity_score,
                            "confidence_classification": cand.confidence_classification,
                            "match_type": cand.match_type,
                        },
                        rulebook_page=rule.provenance.page,
                    )
                )

        hi_cand_ids = {cand.id for _, _, cand in f.high_confidence_matches}
        for img, job, cand in f.all_candidates:
            if cand.id not in hi_cand_ids:
                other_matches.append((f, img, job, cand))

    if other_matches and not high_conf:
        for f, img, job, cand in other_matches[:5]:
            evidence.append(
                EvidenceItemDraft(
                    source_stage="stage2",
                    source_file_id=f.file.id,
                    source_filename=f.final_filename,
                    evidence_type="reverse_image_possible_match",
                    evidence_description=(
                        f"Possible (non-high-confidence) online image match found for "
                        f"'{f.final_filename}' ({img.image_location or 'standalone'}) at "
                        f"{cand.domain or cand.source_page_url} (similarity {cand.similarity_score:.2f})."
                    ),
                    technical_details={
                        "extracted_image_id": img.id,
                        "source_page_url": cand.source_page_url,
                        "domain": cand.domain,
                        "similarity_score": cand.similarity_score,
                        "confidence_classification": cand.confidence_classification,
                    },
                    rulebook_page=rule.provenance.page,
                )
            )

    if any_searched and not high_conf and not other_matches:
        is_copyseeker_run = (
            context.stage2_run is not None
            and context.stage2_run.search_provider == "copyseeker"
        )
        evidence.append(
            EvidenceItemDraft(
                source_stage="stage2",
                evidence_type="reverse_image_no_reliable_match",
                evidence_description=(
                    (
                        f"Stage 2 reverse-image search (Copyseeker) analysed "
                        f"{context.stage2_run.images_analysed} extracted image(s) and found no "
                        "matches. Absence of an online match does not prove originality nor "
                        "imply AI generation."
                    )
                    if is_copyseeker_run
                    else (
                        f"Stage 2 reverse-image search analysed {context.stage2_run.images_analysed} "
                        "extracted image(s) and found no reliable online source matches. Absence of an "
                        "online match does not prove originality nor imply AI generation."
                    )
                ),
                technical_details={
                    "search_provider": context.stage2_run.search_provider,
                    "images_analysed": context.stage2_run.images_analysed,
                    "images_no_reliable_match": context.stage2_run.images_no_reliable_match,
                },
                rulebook_page=rule.provenance.page,
            )
        )

    return high_conf, other_matches, any_searched, provider_unavailable, evidence


def _evaluate_external_assets_or_plagiarism_rule(
    rule: CompetitionRule,
    context: EvaluationContext,
    applicability: RuleApplicability,
    applicability_reason: str,
) -> RuleEvaluationDraft:
    """
    Evaluate external-asset and plagiarism rules using Stage 2 reverse-image discovery
    while strictly preserving rulebook ambiguities and never equating online matches with
    automatic violations.
    """
    # Explicit permission rules (e.g. built-in brushes, internet inspiration, HDRIs, DM external assets allowed)
    if rule.status == RuleStatus.ALLOWED and not rule.ambiguity_flag:
        return _make_draft(
            rule,
            context,
            applicability=applicability,
            applicability_reason=applicability_reason,
            status=RuleComplianceStatus.COMPLIANT,
            severity=FindingSeverity.INFO,
            explanation=(
                f"Permissive rulebook provision ({rule.title}, page {rule.provenance.page}): "
                f"{rule.summary} No restriction violated."
            ),
            requires_human_review=False,
            evidence_items=[
                EvidenceItemDraft(
                    source_stage="rulebook",
                    evidence_type="permissive_rule_provision",
                    evidence_description=f"Rulebook explicitly allows: {rule.provenance.original_text}",
                    rulebook_page=rule.provenance.page,
                )
            ],
        )

    high_conf, other_matches, any_searched, provider_unavail, ev_items = (
        _collect_stage2_image_source_evidence(context, rule)
    )
    all_unscored_copyseeker = bool(high_conf) and all(
        job.search_provider == "copyseeker"
        or (cand.evidence_json or {}).get("confidence_applicable") is False
        for _, _, job, cand in high_conf
    )

    # Rulebook explicitly leaves external assets unspecified (e.g. Online Graphic Design)
    if rule.status == RuleStatus.UNSPECIFIED:
        return _make_draft(
            rule,
            context,
            applicability=applicability,
            applicability_reason=applicability_reason,
            status=RuleComplianceStatus.MANUAL_REVIEW,
            severity=FindingSeverity.LOW,
            explanation=(
                f"The official rulebook does not specify an external-asset policy for "
                f"{context.competition.display_name} (page {rule.provenance.page}). "
                + (
                    (
                        f"Stage 2 (Copyseeker) returned {len(high_conf)} online source match(es) "
                        "for evaluator context (no confidence score supplied)."
                        if all_unscored_copyseeker
                        else f"Stage 2 identified {len(high_conf)} high-confidence online image match(es) "
                        "for evaluator context."
                    )
                    if high_conf
                    else "No automated external-asset violation can be established."
                )
            ),
            requires_human_review=True,
            manual_review_action=(
                "Confirm organizer policy on external assets for this competition and inspect any "
                "online image matches for plagiarism."
            ),
            evidence_items=ev_items,
        )

    # Ambiguous / contradictory external asset rules (e.g. 3D Animation P7 vs P8, 3D Sculpting Rules 4/7/18)
    if rule.ambiguity_flag or rule.status == RuleStatus.AMBIGUOUS:
        match_summary = (
            (
                f"Stage 2 reverse-image discovery (Copyseeker) returned {len(high_conf)} "
                "online source match(es) attached below as evidence for human review."
                if all_unscored_copyseeker
                else f"Stage 2 reverse-image discovery found {len(high_conf)} high-confidence candidate "
                "online match(es) attached below as supporting evidence."
            )
            if high_conf
            else (
                "Stage 2 reverse-image search found no matches."
                if any_searched
                else "Stage 2 reverse-image search was unavailable or did not run."
            )
        )
        return _make_draft(
            rule,
            context,
            applicability=applicability,
            applicability_reason=applicability_reason,
            status=RuleComplianceStatus.MANUAL_REVIEW,
            severity=FindingSeverity.MEDIUM if high_conf else FindingSeverity.LOW,
            explanation=(
                f"Rulebook ambiguity preserved (page {rule.provenance.page}): "
                f"{rule.ambiguity_reason or rule.summary} {match_summary} "
                "Because the official rulebook contains conflicting or unclear clauses, no "
                "definitive automated compliance decision is made; human review is required."
            ),
            requires_human_review=True,
            manual_review_action=(
                "Resolve conflicting rulebook clauses with competition organizers and manually "
                "inspect any attached external-asset evidence, attribution notes, and modifications."
            ),
            evidence_items=ev_items,
        )

    # Photoshop Battle mandatory stock image count (>= 6 of 15 provided)
    if rule.rule_id == "photoshop_battle.stock_image_usage":
        min_required = int(rule.parameters.get("min_mandatory_stock_images", 6))
        max_provided = int(rule.parameters.get("max_provided_stock_images", 15))
        stock_summary = context.organizer_evidence.stock_pack_matches

        if stock_summary.packs_available > 0:
            stock_ev_items: list[EvidenceItemDraft] = list(ev_items)
            stock_ev_items.append(
                EvidenceItemDraft(
                    source_stage="organizer_evidence",
                    evidence_type="official_stock_pack_match_summary",
                    evidence_description=(
                        f"Matched submission against {stock_summary.packs_available} official stock pack(s) "
                        f"({stock_summary.verified_packs_available} verified, {stock_summary.total_catalogued_assets} "
                        f"catalogued asset(s)): {len(stock_summary.distinct_exact_asset_ids)} distinct exact SHA-256 "
                        f"match(es) ({len(stock_summary.distinct_verified_exact_asset_ids)} from verified packs) and "
                        f"{len(stock_summary.distinct_visual_candidate_asset_ids)} separate visual-similarity (dHash) "
                        "candidate(s)."
                    ),
                    technical_details={
                        "organizer_evidence_ids": stock_summary.pack_evidence_ids,
                        "verified_pack_evidence_ids": stock_summary.verified_pack_evidence_ids,
                        "total_catalogued_assets": stock_summary.total_catalogued_assets,
                        "distinct_exact_sha256_count": len(stock_summary.distinct_exact_asset_ids),
                        "distinct_verified_exact_sha256_count": len(
                            stock_summary.distinct_verified_exact_asset_ids
                        ),
                        "distinct_visual_similarity_count": len(
                            stock_summary.distinct_visual_candidate_asset_ids
                        ),
                        "min_mandatory_stock_images": min_required,
                        "max_provided_stock_images": max_provided,
                        "exact_matches": [
                            {
                                "organizer_evidence_id": m.organizer_evidence_id,
                                "verification_status": m.organizer_verification_status,
                                "asset_file_id": m.asset_file_id,
                                "asset_filename": m.asset_filename,
                                "asset_sha256": m.asset_sha256,
                                "submission_file_id": m.submission_file_id,
                                "submission_filename": m.submission_filename,
                                "extracted_image_id": m.extracted_image_id,
                            }
                            for m in stock_summary.exact_sha256_matches[:30]
                        ],
                        "visual_similarity_candidates": [
                            {
                                "organizer_evidence_id": m.organizer_evidence_id,
                                "verification_status": m.organizer_verification_status,
                                "asset_file_id": m.asset_file_id,
                                "asset_filename": m.asset_filename,
                                "hamming_distance": m.hamming_distance,
                                "submission_file_id": m.submission_file_id,
                                "extracted_image_id": m.extracted_image_id,
                                "disclaimer": "Visual similarity candidate only — does not prove usage.",
                            }
                            for m in stock_summary.visual_similarity_matches[:30]
                        ],
                    },
                    rulebook_page=rule.provenance.page,
                )
            )

            verified_exact_count = len(stock_summary.distinct_verified_exact_asset_ids)
            any_exact_count = len(stock_summary.distinct_exact_asset_ids)
            visual_count = len(stock_summary.distinct_visual_candidate_asset_ids)

            if stock_summary.verified_packs_available > 0 and verified_exact_count >= min_required:
                return _make_draft(
                    rule,
                    context,
                    applicability=applicability,
                    applicability_reason=applicability_reason,
                    status=RuleComplianceStatus.COMPLIANT,
                    severity=FindingSeverity.INFO,
                    explanation=(
                        f"Cryptographic SHA-256 matching against verified organizer stock pack(s) "
                        f"confirmed {verified_exact_count} distinct official stock asset(s) "
                        f"(minimum required: {min_required} of up to {max_provided})."
                    ),
                    requires_human_review=False,
                    evidence_items=stock_ev_items,
                )

            return _make_draft(
                rule,
                context,
                applicability=applicability,
                applicability_reason=applicability_reason,
                status=RuleComplianceStatus.MANUAL_REVIEW,
                severity=FindingSeverity.MEDIUM,
                explanation=(
                    f"Official organizer stock pack(s) are loaded ({stock_summary.total_catalogued_assets} "
                    f"asset(s); {stock_summary.verified_packs_available} verified pack(s)). "
                    f"Found {any_exact_count} distinct exact SHA-256 match(es) ({verified_exact_count} "
                    f"verified) and {visual_count} separate visual-similarity (dHash) candidate(s), "
                    f"below {min_required} verified exact matches. Because compositing/editing alters "
                    "file hashes and visual similarity cannot automatically establish usage, human "
                    "evaluator inspection of the artwork and PSD layers is required."
                ),
                requires_human_review=True,
                manual_review_action=(
                    f"Inspect exact SHA-256 matches ({any_exact_count}), visual-similarity candidates "
                    f"({visual_count}), and PSD layers against the official stock pack to confirm "
                    f"at least {min_required} supplied stock images were used."
                ),
                evidence_items=stock_ev_items,
            )

        return _make_draft(
            rule,
            context,
            applicability=applicability,
            applicability_reason=applicability_reason,
            status=RuleComplianceStatus.MANUAL_REVIEW,
            severity=FindingSeverity.MEDIUM,
            explanation=(
                "No official event-day stock image pack (up to 15 images) has been uploaded in "
                "Organizer Evidence to verify that at least 6 supplied stock images were incorporated. "
                "Human evaluator inspection of the final artwork and PSD layers is required."
            ),
            requires_human_review=True,
            manual_review_action=(
                "Upload the official event-day stock pack in Organizer Evidence or manually compare "
                "the submitted final image and PSD layers to verify at least 6 provided stock images were used."
            ),
            evidence_items=ev_items
            + [
                EvidenceItemDraft(
                    source_stage="rulebook",
                    evidence_type="external_reference_pack_unavailable",
                    evidence_description=(
                        "Official event-day stock image pack (up to 15 images) has not yet been "
                        "uploaded to Organizer Evidence."
                    ),
                    rulebook_page=rule.provenance.page,
                )
            ],
        )

    # Photoshop Battle external asset definition — enrich with official stock pack provenance if available
    if (
        rule.rule_id == "photoshop_battle.external_asset_definition"
        and context.organizer_evidence.stock_pack_matches.packs_available > 0
    ):
        sm = context.organizer_evidence.stock_pack_matches
        ev_items.append(
            EvidenceItemDraft(
                source_stage="organizer_evidence",
                evidence_type="official_stock_pack_provenance",
                evidence_description=(
                    f"Official stock pack(s) available ({sm.verified_packs_available}/{sm.packs_available} verified): "
                    f"{len(sm.distinct_exact_asset_ids)} exact SHA-256 official stock match(es) identified "
                    f"and {len(sm.distinct_visual_candidate_asset_ids)} visual similarity candidate(s) noted separately."
                ),
                technical_details={
                    "organizer_evidence_ids": sm.pack_evidence_ids,
                    "distinct_exact_sha256_count": len(sm.distinct_exact_asset_ids),
                    "distinct_visual_similarity_count": len(sm.distinct_visual_candidate_asset_ids),
                },
                rulebook_page=rule.provenance.page,
            )
        )

    # 3D Sculpting basic stencils rule
    if rule.rule_id == "3d_sculpting_battle.basic_stencils":
        return _make_draft(
            rule,
            context,
            applicability=applicability,
            applicability_reason=applicability_reason,
            status=RuleComplianceStatus.NOT_VERIFIABLE,
            severity=FindingSeverity.LOW,
            explanation=(
                "Automated file inspection cannot determine whether sculpting stencils used were "
                "strictly basic surface-displacing stencils."
            ),
            requires_human_review=True,
            manual_review_action="Review sculpting screenshots and raw 3D file for stencil usage if disputed.",
            evidence_items=ev_items,
        )

    # Prohibited external assets / plagiarism rules
    if high_conf:
        if all_unscored_copyseeker:
            return _make_draft(
                rule,
                context,
                applicability=applicability,
                applicability_reason=applicability_reason,
                status=RuleComplianceStatus.MANUAL_REVIEW,
                severity=FindingSeverity.MEDIUM,
                explanation=(
                    f"Stage 2 reverse-image search (Copyseeker) returned {len(high_conf)} "
                    "online source match(es) for human review (Copyseeker does not supply a "
                    "confidence score). Online source matches are supporting evidence only "
                    "and are NOT automatic proof of plagiarism or a rule violation; a human "
                    "evaluator must determine compliance against the rulebook."
                ),
                requires_human_review=True,
                manual_review_action=(
                    "Open each matched Copyseeker source URL, inspect page titles and matching "
                    "image URLs against the submitted artwork/layers and any allowed exceptions "
                    "before determining compliance."
                ),
                evidence_items=ev_items,
            )

        domains = sorted({cand.domain or "online source" for _, _, _, cand in high_conf})
        return _make_draft(
            rule,
            context,
            applicability=applicability,
            applicability_reason=applicability_reason,
            status=RuleComplianceStatus.POTENTIAL_VIOLATION,
            severity=FindingSeverity.HIGH,
            explanation=(
                f"Stage 2 reverse-image search found {len(high_conf)} high-confidence online "
                f"image match(es) (domains: {', '.join(domains[:5])}). An online match is NOT "
                "automatic proof of a rule violation: a human evaluator must verify whether the "
                "matched image is a provided stock asset, an allowed exception, substantially "
                "modified, or prohibited external/plagiarized content."
            ),
            requires_human_review=True,
            manual_review_action=(
                "Open each matched source URL and compare it against the submitted artwork/layers "
                "and any provided stock pack or allowed exceptions before determining a violation."
            ),
            evidence_items=ev_items,
        )

    if other_matches:
        return _make_draft(
            rule,
            context,
            applicability=applicability,
            applicability_reason=applicability_reason,
            status=RuleComplianceStatus.MANUAL_REVIEW,
            severity=FindingSeverity.MEDIUM,
            explanation=(
                f"Stage 2 reverse-image search returned {len(other_matches)} lower-confidence "
                "possible source match(es). Human inspection is required to assess relevance."
            ),
            requires_human_review=True,
            manual_review_action="Inspect candidate image matches and compare against submitted artwork.",
            evidence_items=ev_items,
        )

    if provider_unavail or not context.stage2_available:
        return _make_draft(
            rule,
            context,
            applicability=applicability,
            applicability_reason=applicability_reason,
            status=RuleComplianceStatus.NOT_VERIFIABLE,
            severity=FindingSeverity.MEDIUM,
            explanation=(
                "Image-source discovery could not be performed automatically (Stage 2 unavailable "
                "or reverse-image-search provider not configured). Human inspection is required."
            ),
            requires_human_review=True,
            manual_review_action=(
                "Perform manual visual/reverse-image checks on key assets and inspect progress "
                "screenshots and source files."
            ),
            evidence_items=ev_items,
        )

    return _make_draft(
        rule,
        context,
        applicability=applicability,
        applicability_reason=applicability_reason,
        status=RuleComplianceStatus.MANUAL_REVIEW,
        severity=FindingSeverity.INFO,
        explanation=(
            "Stage 2 reverse-image search found no reliable online source matches for extracted "
            "images. Absence of an online match does not guarantee zero external assets or "
            "originality (and does not imply AI generation); human review remains required."
        ),
        requires_human_review=True,
        manual_review_action=(
            "Spot-check progress screenshots and layered/3D source files to confirm originality."
        ),
        evidence_items=ev_items,
    )


def _evaluate_naming_rule(
    rule: CompetitionRule,
    context: EvaluationContext,
    applicability: RuleApplicability,
    applicability_reason: str,
) -> RuleEvaluationDraft:
    """
    Evaluate Stage 2 naming convention results alongside the rulebook's file_naming entry.

    CRITICAL RULES:
    - IIT code `47` is confirmed.
    - IIT code `37` is the configured fixed TEMPORARY code for offline events and MUST NEVER
      be treated as a violation.
    - Unresolved PSB and 3DS IIT-code mappings remain configurable and are never silently resolved.
    """
    s2 = context.stage2_run
    if s2 is None or not context.stage2_available:
        return _make_draft(
            rule,
            context,
            applicability=applicability,
            applicability_reason=applicability_reason,
            status=RuleComplianceStatus.NOT_VERIFIABLE,
            severity=FindingSeverity.LOW,
            explanation=(
                f"The official rulebook does not specify exact filename rules for "
                f"{context.competition.display_name} (page {rule.provenance.page}), and Stage 2 "
                "naming convention validation has not completed."
            ),
            requires_human_review=True,
            manual_review_action="Run Stage 2 naming convention standardization or verify filenames manually.",
            evidence_items=[
                EvidenceItemDraft(
                    source_stage="stage2",
                    evidence_type="missing_stage2_naming",
                    evidence_description="Stage 2 naming convention validation data is unavailable.",
                    rulebook_page=rule.provenance.page,
                )
            ],
        )

    iit_status_label = "TEMPORARY" if s2.is_temporary_iit_code else "CONFIRMED"
    expected_prefix = f"{s2.iit_code}_{s2.event_code}_"
    evidence: list[EvidenceItemDraft] = [
        EvidenceItemDraft(
            source_stage="stage2",
            evidence_type="naming_convention_summary",
            evidence_description=(
                f"Stage 2 validated {s2.total_files_inspected} file(s) against operational prefix "
                f"'{expected_prefix}' (IIT code '{s2.iit_code}' [{iit_status_label}], event code "
                f"'{s2.event_code}'): {s2.already_compliant_files} already compliant, "
                f"{s2.renamed_files} standardized, {s2.collision_count} collision suffix(es), "
                f"{s2.failed_renames} failed rename(s)."
            ),
            technical_details={
                "iit_code": s2.iit_code,
                "iit_code_status": iit_status_label,
                "is_temporary_iit_code": s2.is_temporary_iit_code,
                "iit_code_source": s2.iit_code_source,
                "iit_code_note": s2.iit_code_note,
                "event_code": s2.event_code,
                "expected_prefix": expected_prefix,
                "total_files_inspected": s2.total_files_inspected,
                "already_compliant_files": s2.already_compliant_files,
                "renamed_files": s2.renamed_files,
                "failed_renames": s2.failed_renames,
                "collision_count": s2.collision_count,
                "skipped_files": s2.skipped_files,
            },
            rulebook_page=rule.provenance.page,
        )
    ]

    failed_files: list[FileEvidenceSummary] = []
    for f in context.files:
        rop = f.rename_op
        if rop is None:
            continue
        if rop.status == RenameStatus.FAILED.value:
            failed_files.append(f)
            evidence.append(
                EvidenceItemDraft(
                    source_stage="stage2",
                    source_file_id=f.file.id,
                    source_filename=f.file.original_filename,
                    evidence_type="rename_failed",
                    evidence_description=(
                        f"Stage 2 failed to rename '{f.file.original_filename}': "
                        f"{rop.error_message or rop.reason}"
                    ),
                    technical_details={
                        "original_filename": rop.original_filename,
                        "expected_prefix": rop.expected_prefix,
                        "status": rop.status,
                        "error_message": rop.error_message,
                    },
                    rulebook_page=rule.provenance.page,
                )
            )
        elif rop.collision_detected:
            evidence.append(
                EvidenceItemDraft(
                    source_stage="stage2",
                    source_file_id=f.file.id,
                    source_filename=rop.final_filename or f.file.original_filename,
                    evidence_type="rename_collision_resolved",
                    evidence_description=(
                        f"Filename collision resolved for '{rop.original_filename}' -> "
                        f"'{rop.final_filename}' ({rop.collision_resolution or 'deterministic suffix'})."
                    ),
                    technical_details={
                        "original_filename": rop.original_filename,
                        "final_filename": rop.final_filename,
                    },
                    rulebook_page=rule.provenance.page,
                )
            )

    if failed_files or s2.failed_renames > 0:
        return _make_draft(
            rule,
            context,
            applicability=applicability,
            applicability_reason=applicability_reason,
            status=RuleComplianceStatus.POTENTIAL_VIOLATION,
            severity=FindingSeverity.MEDIUM,
            explanation=(
                f"Stage 2 encountered {s2.failed_renames} failed file renaming operation(s) under "
                f"operational convention '{expected_prefix}<ORIGINAL_FILENAME>' (IIT code "
                f"'{s2.iit_code}' [{iit_status_label}]). Note that the official rulebook leaves "
                "naming conventions unspecified/deferred; evaluator review is required for failed files."
            ),
            requires_human_review=True,
            manual_review_action=(
                "Inspect the files that failed Stage 2 renaming and verify whether manual renaming "
                "or exclusion is appropriate."
            ),
            evidence_items=evidence,
        )

    temp_note = (
        f" Configured fixed TEMPORARY IIT code '{s2.iit_code}' is explicitly labelled TEMPORARY "
        "and is NOT treated as a violation; update configuration once the official offline IIT code is confirmed."
        if s2.is_temporary_iit_code
        else f" Confirmed IIT code '{s2.iit_code}' verified."
    )
    unresolved_note = (
        " Unresolved PSB/3DS IIT-code mappings remain configurable via centralized environment settings."
        if context.competition.competition_id in ("photoshop_battle", "3d_sculpting_battle")
        else ""
    )

    return _make_draft(
        rule,
        context,
        applicability=applicability,
        applicability_reason=applicability_reason,
        status=RuleComplianceStatus.COMPLIANT,
        severity=FindingSeverity.INFO,
        explanation=(
            f"All processed submission files satisfy the Stage 2 operational naming convention "
            f"'{expected_prefix}<ORIGINAL_FILENAME>' with original filenames preserved and zero "
            f"rename failures ({s2.already_compliant_files} already compliant, {s2.renamed_files} "
            f"standardized).{temp_note}{unresolved_note} Note: the printed rulebook itself marks "
            "formal naming instructions as unspecified/deferred."
        ),
        requires_human_review=False,
        evidence_items=evidence,
    )


def _evaluate_file_format_or_deliverable_rule(
    rule: CompetitionRule,
    context: EvaluationContext,
    applicability: RuleApplicability,
    applicability_reason: str,
) -> RuleEvaluationDraft:
    """
    Evaluate Stage 1 file-format, conversion, integrity, and deliverable-presence rules.
    Never treats UNSPECIFIED extensions as violations and never invents unstated extensions.
    """
    rid = rule.rule_id
    evidence: list[EvidenceItemDraft] = []

    # Check explicitly prohibited formats across submission (if competition defines any)
    prohibited_files = [
        f
        for f in context.files
        if f.file.processing_status == FileProcessingOutcome.EXPLICITLY_PROHIBITED.value
        or f.file.rule_policy_status == "prohibited"
    ]
    corrupted_files = [f for f in context.files if f.is_corrupted]
    unspecified_files = [
        f
        for f in context.files
        if f.file.processing_status == FileProcessingOutcome.UNSPECIFIED.value
        or f.file.rule_policy_status == "unspecified"
    ]
    converted_files = [f for f in context.files if f.was_converted]
    failed_conversions = [f for f in context.files if f.conversion_failed]

    for f in prohibited_files:
        evidence.append(
            EvidenceItemDraft(
                source_stage="stage1",
                source_file_id=f.file.id,
                source_filename=f.final_filename,
                evidence_type="prohibited_file_format",
                evidence_description=(
                    f"File '{f.file.original_filename}' has format '{f.file.detected_format}' "
                    "which is explicitly prohibited by the rulebook."
                ),
                technical_details={
                    "original_extension": f.file.original_extension,
                    "detected_format": f.file.detected_format,
                    "processing_status": f.file.processing_status,
                },
                rulebook_page=rule.provenance.page,
            )
        )

    for f in converted_files:
        evidence.append(
            EvidenceItemDraft(
                source_stage="stage1",
                source_file_id=f.file.id,
                source_filename=f.final_filename,
                evidence_type="stage1_conversion_performed",
                evidence_description=(
                    f"Stage 1 converted '{f.file.original_filename}' ({f.file.detected_format}) "
                    f"to '{f.final_filename}' ({f.effective_format}) to satisfy deliverable format requirements."
                ),
                technical_details={
                    "original_filename": f.file.original_filename,
                    "processed_filename": f.file.processed_filename,
                    "source_format": f.file.detected_format,
                    "target_format": f.effective_format,
                },
                rulebook_page=rule.provenance.page,
            )
        )

    for f in failed_conversions:
        evidence.append(
            EvidenceItemDraft(
                source_stage="stage1",
                source_file_id=f.file.id,
                source_filename=f.file.original_filename,
                evidence_type="stage1_conversion_failed",
                evidence_description=(
                    f"Stage 1 conversion failed for '{f.file.original_filename}': {f.file.reason}"
                ),
                technical_details={
                    "detected_format": f.file.detected_format,
                    "processing_status": f.file.processing_status,
                    "reason": f.file.reason,
                },
                rulebook_page=rule.provenance.page,
            )
        )

    # 1. Explicit "format unspecified" rulebook entries (PSB final image, 3DS extensions)
    if rule.status == RuleStatus.UNSPECIFIED:
        for f in unspecified_files[:10]:
            evidence.append(
                EvidenceItemDraft(
                    source_stage="stage1",
                    source_file_id=f.file.id,
                    source_filename=f.final_filename,
                    evidence_type="unspecified_extension_observed",
                    evidence_description=(
                        f"File '{f.final_filename}' (extension '{f.file.original_extension}', "
                        f"detected '{f.file.detected_format}') is marked 'unspecified' by the "
                        "rules engine because the rulebook omits an explicit extension requirement."
                    ),
                    technical_details={
                        "original_extension": f.file.original_extension,
                        "detected_format": f.file.detected_format,
                        "deliverable_category": f.file.deliverable_category,
                    },
                    rulebook_page=rule.provenance.page,
                )
            )
        return _make_draft(
            rule,
            context,
            applicability=applicability,
            applicability_reason=applicability_reason,
            status=RuleComplianceStatus.MANUAL_REVIEW,
            severity=FindingSeverity.LOW,
            explanation=(
                f"The official rulebook does not specify exact file extensions for this requirement "
                f"(page {rule.provenance.page}). Observed unspecified-format files ({len(unspecified_files)}) "
                "are NOT automatically marked as violations; evaluator confirmation is required."
            ),
            requires_human_review=True,
            manual_review_action=(
                "Verify that submitted file formats match organizer event-day instructions without "
                "treating unspecified extensions as automatic violations."
            ),
            evidence_items=evidence,
        )

    # 2. Photoshop Battle deliverables
    if rid == "photoshop_battle.submission_deliverables":
        psd_files = [
            f for f in context.files
            if (f.effective_format == "psd" or f.final_extension == ".psd") and not f.is_corrupted
        ]
        corrupt_psd = [
            f for f in context.files
            if (f.file.original_extension.lower() == ".psd" or f.file.deliverable_category == "original_psd")
            and f.is_corrupted
        ]
        pdf_files = [f for f in _find_pdf_writeup_files(context) if not f.is_corrupted]
        corrupt_pdf = [f for f in _find_pdf_writeup_files(context) if f.is_corrupted]
        final_images = [
            f
            for f in context.files
            if (
                f.file.deliverable_category == "final_image"
                or (
                    f.file.file_category == "image"
                    and f not in _find_screenshot_files(context)
                )
            )
            and not f.is_corrupted
        ]
        screenshots = [f for f in _find_screenshot_files(context) if not f.is_corrupted]

        for label, group in (
            ("original_psd", psd_files),
            ("write_up_pdf", pdf_files),
            ("final_image", final_images),
            ("progress_screenshots", screenshots[:5]),
        ):
            for f in group:
                evidence.append(
                    EvidenceItemDraft(
                        source_stage="stage1",
                        source_file_id=f.file.id,
                        source_filename=f.final_filename,
                        evidence_type=f"deliverable_{label}_present",
                        evidence_description=(
                            f"Deliverable '{label}' matched file '{f.final_filename}' "
                            f"(format={f.effective_format}, status={f.file.processing_status})."
                        ),
                        technical_details={
                            "deliverable_category": f.file.deliverable_category,
                            "detected_format": f.file.detected_format,
                            "processed_format": f.file.processed_format,
                            "processing_status": f.file.processing_status,
                        },
                        rulebook_page=rule.provenance.page,
                    )
                )

        missing_core: list[str] = []
        if not psd_files:
            missing_core.append("original .psd file" + (" (uploaded PSD is corrupted)" if corrupt_psd else ""))
        if not pdf_files:
            missing_core.append("separate .pdf write-up" + (" (uploaded PDF is corrupted)" if corrupt_pdf else ""))
        if not final_images:
            missing_core.append("final created image")

        if prohibited_files or missing_core:
            for cf in corrupt_psd + corrupt_pdf:
                evidence.append(
                    EvidenceItemDraft(
                        source_stage="stage1",
                        source_file_id=cf.file.id,
                        source_filename=cf.file.original_filename,
                        evidence_type="corrupted_required_deliverable",
                        evidence_description=f"Required deliverable '{cf.file.original_filename}' is corrupted/unreadable: {cf.file.reason}",
                        rulebook_page=rule.provenance.page,
                    )
                )
            return _make_draft(
                rule,
                context,
                applicability=applicability,
                applicability_reason=applicability_reason,
                status=RuleComplianceStatus.VIOLATION,
                severity=FindingSeverity.CRITICAL,
                explanation=(
                    f"Missing or unreadable mandatory Photoshop Battle deliverable(s): "
                    f"{', '.join(missing_core)}."
                    + (f" Found {len(screenshots)} screenshot file(s) in archive." if screenshots else "")
                ),
                requires_human_review=True,
                manual_review_action="Confirm missing required deliverable(s) with the team/organizers.",
                evidence_items=evidence,
            )

        if len(screenshots) >= 12:
            return _make_draft(
                rule,
                context,
                applicability=applicability,
                applicability_reason=applicability_reason,
                status=RuleComplianceStatus.COMPLIANT,
                severity=FindingSeverity.INFO,
                explanation=(
                    f"All mandatory Photoshop Battle deliverables are present and readable: "
                    f"{len(psd_files)} .psd file(s), {len(pdf_files)} .pdf write-up(s), "
                    f"{len(final_images)} final image(s), and {len(screenshots)} screenshot(s)."
                ),
                requires_human_review=False,
                evidence_items=evidence,
            )

        return _make_draft(
            rule,
            context,
            applicability=applicability,
            applicability_reason=applicability_reason,
            status=RuleComplianceStatus.MANUAL_REVIEW,
            severity=FindingSeverity.LOW,
            explanation=(
                f"Core package deliverables are present ({len(psd_files)} .psd, {len(pdf_files)} .pdf "
                f"write-up, {len(final_images)} final image(s)), with {len(screenshots)} screenshot(s) "
                "inside the uploaded package. Because the 12 interval screenshots are also submitted "
                "via Google Form (Rule 11), screenshot completeness requires human verification against "
                "Google Form logs."
            ),
            requires_human_review=True,
            manual_review_action=(
                "Cross-check the 12 required 30-minute screenshots against Google Form submission "
                "records (and inspect the final image format)."
            ),
            evidence_items=evidence,
        )

    # 3. 3D Sculpting Battle deliverables
    if rid == "3d_sculpting_battle.submission_deliverables":
        models_3d = [f for f in _find_3d_model_files(context) if not f.is_corrupted]
        renders = [
            f
            for f in context.files
            if f.file.file_category == "image"
            and f not in _find_screenshot_files(context)
            and not f.is_corrupted
        ]
        required_views = ("isometric", "front", "side", "top")
        detected_views: dict[str, list[str]] = {v: [] for v in required_views}
        for r in renders:
            low = r.file.original_path.lower()
            if "iso" in low:
                detected_views["isometric"].append(r.final_filename)
            if "front" in low:
                detected_views["front"].append(r.final_filename)
            if "side" in low or "left" in low or "right" in low:
                detected_views["side"].append(r.final_filename)
            if "top" in low:
                detected_views["top"].append(r.final_filename)

        for m in models_3d:
            note = (
                " (unsupported proprietary 3D format — allowed by Rule 2, internals not parseable)"
                if m.three_d_is_unsupported_proprietary
                else ""
            )
            evidence.append(
                EvidenceItemDraft(
                    source_stage="stage1",
                    source_file_id=m.file.id,
                    source_filename=m.final_filename,
                    evidence_type="raw_3d_model_present",
                    evidence_description=(
                        f"Raw 3D model file '{m.final_filename}' (ext='{m.file.original_extension}', "
                        f"format='{m.effective_format}') present.{note}"
                    ),
                    technical_details={
                        "is_unsupported_proprietary": m.three_d_is_unsupported_proprietary,
                        "geometry": m.three_d_geometry_summary,
                    },
                    rulebook_page=rule.provenance.page,
                )
            )
        for r in renders:
            evidence.append(
                EvidenceItemDraft(
                    source_stage="stage1",
                    source_file_id=r.file.id,
                    source_filename=r.final_filename,
                    evidence_type="sculpt_render_present",
                    evidence_description=f"3D render image '{r.final_filename}' ({r.effective_format}) present.",
                    rulebook_page=rule.provenance.page,
                )
            )

        if not models_3d or not renders:
            missing_parts = []
            if not models_3d:
                missing_parts.append("raw 3D model file")
            if not renders:
                missing_parts.append("required view renders (isometric, front, side, top)")
            return _make_draft(
                rule,
                context,
                applicability=applicability,
                applicability_reason=applicability_reason,
                status=RuleComplianceStatus.VIOLATION,
                severity=FindingSeverity.CRITICAL,
                explanation=(
                    f"Missing mandatory 3D Sculpting Battle deliverable(s): {', '.join(missing_parts)}."
                ),
                requires_human_review=True,
                manual_review_action="Verify whether missing 3D model or render files were omitted from the submission.",
                evidence_items=evidence,
            )

        missing_views = [v for v, names in detected_views.items() if not names]
        if not missing_views:
            return _make_draft(
                rule,
                context,
                applicability=applicability,
                applicability_reason=applicability_reason,
                status=RuleComplianceStatus.COMPLIANT,
                severity=FindingSeverity.INFO,
                explanation=(
                    f"Raw 3D model ({len(models_3d)} file(s)) and all four required render views "
                    f"(isometric, front, side, top; {len(renders)} total render(s)) are present."
                ),
                requires_human_review=False,
                evidence_items=evidence,
            )

        return _make_draft(
            rule,
            context,
            applicability=applicability,
            applicability_reason=applicability_reason,
            status=RuleComplianceStatus.MANUAL_REVIEW,
            severity=FindingSeverity.MEDIUM,
            explanation=(
                f"Raw 3D model ({len(models_3d)} file(s)) and {len(renders)} render image(s) are "
                f"present, but filenames did not explicitly confirm view angle(s): "
                f"{', '.join(missing_views)}. Visual evaluator inspection is required to confirm "
                "all four mandatory angles (isometric, front, side, top)."
            ),
            requires_human_review=True,
            manual_review_action=(
                f"Visually inspect the {len(renders)} submitted render(s) to confirm isometric, "
                "front, side, and top views are all included."
            ),
            evidence_items=evidence,
        )

    # 4. 3D Sculpting alpha map creation video proof (conditional)
    if rid == "3d_sculpting_battle.alpha_map_video_proof":
        org_alpha_proofs = context.organizer_evidence.alpha_map_proofs
        if org_alpha_proofs:
            for ap in org_alpha_proofs:
                evidence.append(
                    EvidenceItemDraft(
                        source_stage="organizer_evidence",
                        source_filename=ap.original_filename,
                        evidence_type="alpha_map_proof_record",
                        evidence_description=(
                            f"Organizer alpha-map proof '{ap.original_filename}' "
                            f"(id={ap.id}, status={ap.verification_status}, "
                            f"source={ap.source_platform or ap.source_type}, "
                            f"source_timestamp={ap.source_timestamp_raw or 'unspecified'}, "
                            f"imported_at={ap.imported_at.isoformat()})."
                        ),
                        technical_details={
                            "organizer_evidence_id": ap.id,
                            "evidence_category": ap.evidence_category,
                            "verification_status": ap.verification_status,
                            "sha256": ap.sha256,
                            "source_platform": ap.source_platform,
                            "source_timestamp_raw": ap.source_timestamp_raw,
                            "source_timezone": ap.source_timezone,
                            "imported_at": ap.imported_at.isoformat() if ap.imported_at else None,
                            "evaluator_notes": ap.evaluator_notes,
                            "video_inspection": (ap.metadata_json or {}).get("video_inspection"),
                        },
                        rulebook_page=rule.provenance.page,
                    )
                )

            verified_proofs = [
                p
                for p in org_alpha_proofs
                if p.verification_status == EvidenceVerificationStatus.VERIFIED.value
            ]
            rejected_proofs = [
                p
                for p in org_alpha_proofs
                if p.verification_status == EvidenceVerificationStatus.REJECTED.value
            ]

            if verified_proofs:
                return _make_draft(
                    rule,
                    context,
                    applicability=applicability,
                    applicability_reason=applicability_reason,
                    status=RuleComplianceStatus.COMPLIANT,
                    severity=FindingSeverity.INFO,
                    explanation=(
                        f"Evaluator-verified pre-event alpha-map proof ({len(verified_proofs)} item(s), "
                        f"e.g. '{verified_proofs[0].original_filename}') is associated with this submission."
                    ),
                    requires_human_review=False,
                    evidence_items=evidence,
                )

            if rejected_proofs and len(rejected_proofs) == len(org_alpha_proofs):
                return _make_draft(
                    rule,
                    context,
                    applicability=applicability,
                    applicability_reason=applicability_reason,
                    status=RuleComplianceStatus.POTENTIAL_VIOLATION,
                    severity=FindingSeverity.HIGH,
                    explanation=(
                        f"Associated alpha-map proof ({len(rejected_proofs)} item(s)) was marked "
                        "'rejected' by an evaluator. Human review is required to confirm whether "
                        "custom brush alpha maps were used without valid pre-event proof."
                    ),
                    requires_human_review=True,
                    manual_review_action=(
                        "Review the rejected alpha-map proof notes and confirm whether custom alpha "
                        "maps were used in the sculpt before applying any penalty."
                    ),
                    evidence_items=evidence,
                )

            # Uploading an image/video alone NEVER makes alpha-map proof compliant!
            return _make_draft(
                rule,
                context,
                applicability=applicability,
                applicability_reason=applicability_reason,
                status=RuleComplianceStatus.MANUAL_REVIEW,
                severity=FindingSeverity.MEDIUM,
                explanation=(
                    f"{len(org_alpha_proofs)} alpha-map proof file(s) have been uploaded to Organizer "
                    "Evidence, but none have been verified by an evaluator yet. Uploading an image or "
                    "video does NOT automatically establish alpha-map validity or pre-event submission timing."
                ),
                requires_human_review=True,
                manual_review_action=(
                    "Inspect the uploaded alpha-map proof video/image, confirm creation within Blender "
                    "and submission 1 day prior to event start, then verify or reject the evidence."
                ),
                evidence_items=evidence,
            )

        if applicability == RuleApplicability.CONDITIONAL_UNESTABLISHED:
            return _make_draft(
                rule,
                context,
                applicability=applicability,
                applicability_reason=applicability_reason,
                status=RuleComplianceStatus.NOT_VERIFIABLE,
                severity=FindingSeverity.INFO,
                explanation=(
                    "No alpha-map video proof was detected in the archive or Organizer Evidence, and "
                    "automated inspection cannot determine whether custom brush alpha maps were used "
                    "or whether proof was submitted 1 day prior via organizer channels."
                ),
                requires_human_review=True,
                manual_review_action=(
                    "Confirm with organizers whether the team used custom brush alpha maps and "
                    "upload pre-event video proof in Organizer Evidence if applicable."
                ),
                evidence_items=evidence,
            )
        return _make_draft(
            rule,
            context,
            applicability=applicability,
            applicability_reason=applicability_reason,
            status=RuleComplianceStatus.MANUAL_REVIEW,
            severity=FindingSeverity.LOW,
            explanation=(
                "Video evidence referencing alpha maps/brush proof was found in the submission, "
                "but verifying submission 1 day prior to commencement requires organizer evidence."
            ),
            requires_human_review=True,
            manual_review_action="Verify that the alpha-map video proof was submitted 1 day prior to event start.",
            evidence_items=evidence,
        )

    # 5. Online Graphic Design & Design Marathon source + JPEG + 3 work stages
    if rid in (
        "graphic_design_competition.source_and_jpeg_formats",
        "design_marathon.source_and_jpeg_formats",
    ):
        source_files = [
            f
            for f in (_find_source_design_files(context) + _find_3d_model_files(context))
            if not f.is_corrupted
        ]
        # Deduplicate
        source_files = list({f.file.id: f for f in source_files}.values())
        jpegs = [f for f in _find_jpeg_files(context) if not f.is_corrupted]
        screenshots = [f for f in _find_screenshot_files(context) if not f.is_corrupted]
        non_2d_files = [
            f for f in context.files if f.file.file_category in ("video", "model_3d")
        ]

        for label, group in (
            ("source_file", source_files),
            ("jpeg_export", jpegs),
            ("work_stages", screenshots[:6]),
        ):
            for f in group:
                evidence.append(
                    EvidenceItemDraft(
                        source_stage="stage1",
                        source_file_id=f.file.id,
                        source_filename=f.final_filename,
                        evidence_type=f"deliverable_{label}",
                        evidence_description=(
                            f"Deliverable '{label}': '{f.final_filename}' "
                            f"(format={f.effective_format}, converted={f.was_converted})."
                        ),
                        technical_details={
                            "effective_format": f.effective_format,
                            "was_converted": f.was_converted,
                            "deliverable_category": f.file.deliverable_category,
                        },
                        rulebook_page=rule.provenance.page,
                    )
                )

        # Design Marathon Rule 4 has an explicit ambiguity_flag for non-2D categories!
        if rule.ambiguity_flag:
            notes = []
            if not source_files:
                notes.append("no editable source project file detected")
            if not jpegs:
                notes.append("no .jpeg export detected")
            if len(screenshots) < 3:
                notes.append(f"only {len(screenshots)} work-stage screenshot(s) classified (minimum 3)")
            if non_2d_files:
                notes.append(f"{len(non_2d_files)} non-2D deliverable(s) (video/3D) present")
            status = (
                RuleComplianceStatus.POTENTIAL_VIOLATION
                if (not source_files or (not jpegs and not non_2d_files))
                else RuleComplianceStatus.MANUAL_REVIEW
            )
            return _make_draft(
                rule,
                context,
                applicability=applicability,
                applicability_reason=applicability_reason,
                status=status,
                severity=FindingSeverity.MEDIUM if status == RuleComplianceStatus.POTENTIAL_VIOLATION else FindingSeverity.LOW,
                explanation=(
                    f"Rulebook ambiguity preserved (page {rule.provenance.page}): "
                    f"{rule.ambiguity_reason} Observed: {len(source_files)} source file(s), "
                    f"{len(jpegs)} .jpeg export(s), {len(screenshots)} work-stage screenshot(s)."
                    + (f" Observations: {'; '.join(notes)}." if notes else "")
                ),
                requires_human_review=True,
                manual_review_action=(
                    "Verify original project files, final exports (including any non-2D category "
                    "formats such as video/3D/AR), and >=3 work stages per attempted project."
                ),
                evidence_items=evidence,
            )

        # Online Graphic Design (unambiguous Rule 1)
        missing: list[str] = []
        if not source_files:
            missing.append("original editable software file (.psd, .ai, or native software file)")
        if not jpegs:
            missing.append("corresponding .jpeg export")
        if missing or failed_conversions:
            return _make_draft(
                rule,
                context,
                applicability=applicability,
                applicability_reason=applicability_reason,
                status=RuleComplianceStatus.VIOLATION if missing else RuleComplianceStatus.POTENTIAL_VIOLATION,
                severity=FindingSeverity.HIGH,
                explanation=(
                    f"Missing mandatory Graphic Design deliverable(s): {', '.join(missing)}."
                    if missing
                    else "Stage 1 conversion failed while preparing required Graphic Design format(s)."
                ),
                requires_human_review=True,
                manual_review_action="Verify whether the original source file and .jpeg output were supplied.",
                evidence_items=evidence,
            )

        if len(screenshots) < 3:
            return _make_draft(
                rule,
                context,
                applicability=applicability,
                applicability_reason=applicability_reason,
                status=RuleComplianceStatus.POTENTIAL_VIOLATION,
                severity=FindingSeverity.MEDIUM,
                explanation=(
                    f"Original source file(s) ({len(source_files)}) and .jpeg export(s) ({len(jpegs)}) "
                    f"are present, but only {len(screenshots)} work-stage screenshot(s) were "
                    "automatically identified (minimum 3 required). Human verification is needed "
                    "in case progress stages were named non-standardly."
                ),
                requires_human_review=True,
                manual_review_action="Check the submission folder to confirm whether at least 3 work-stage screenshots are included.",
                evidence_items=evidence,
            )

        return _make_draft(
            rule,
            context,
            applicability=applicability,
            applicability_reason=applicability_reason,
            status=RuleComplianceStatus.COMPLIANT,
            severity=FindingSeverity.INFO,
            explanation=(
                f"Satisfied: found {len(source_files)} original software file(s), {len(jpegs)} "
                f".jpeg file(s), and {len(screenshots)} work-stage screenshot(s) (minimum 3)."
            ),
            requires_human_review=False,
            evidence_items=evidence,
        )

    # 6. Online Graphic Design & Design Marathon ZIP folder structure
    if rid in (
        "graphic_design_competition.zip_folder_structure",
        "design_marathon.zip_folder_structure",
    ):
        desc_files = [
            f
            for f in context.files
            if f.file.deliverable_category in ("work_description", "project_description")
            or f.file.file_category in ("document", "text")
        ]
        screenshots = _find_screenshot_files(context)
        evidence.append(
            EvidenceItemDraft(
                source_stage="submission",
                evidence_type="submission_package_structure",
                evidence_description=(
                    f"Upload mode='{context.submission.upload_mode}', uploaded_as_zip={context.uploaded_as_zip}, "
                    f"separate raw/source subfolder detected={context.has_raw_subfolder}, "
                    f"description/document files={len(desc_files)}, stage screenshots={len(screenshots)}."
                ),
                technical_details={
                    "upload_mode": context.submission.upload_mode,
                    "uploaded_as_zip": context.uploaded_as_zip,
                    "has_raw_subfolder": context.has_raw_subfolder,
                    "description_file_count": len(desc_files),
                    "screenshot_count": len(screenshots),
                },
                rulebook_page=rule.provenance.page,
            )
        )

        if not context.uploaded_as_zip:
            return _make_draft(
                rule,
                context,
                applicability=applicability,
                applicability_reason=applicability_reason,
                status=RuleComplianceStatus.VIOLATION,
                severity=FindingSeverity.HIGH,
                explanation=(
                    f"Submission was uploaded as '{context.submission.upload_mode}' rather than "
                    "a .zip folder as explicitly required by the rulebook."
                ),
                requires_human_review=True,
                manual_review_action="Confirm whether the submission was repackaged outside a ZIP archive.",
                evidence_items=evidence,
            )

        issues: list[str] = []
        if not context.has_raw_subfolder:
            issues.append("no separate raw-files subfolder detected inside ZIP")
        if not desc_files:
            issues.append("no separate description/document file identified")
        if rid == "graphic_design_competition.zip_folder_structure" and len(screenshots) < 3:
            issues.append(f"fewer than 3 work-stage screenshots identified ({len(screenshots)})")

        if issues:
            return _make_draft(
                rule,
                context,
                applicability=applicability,
                applicability_reason=applicability_reason,
                status=RuleComplianceStatus.MANUAL_REVIEW,
                severity=FindingSeverity.MEDIUM,
                explanation=(
                    f"Submission was uploaded as a .zip archive, but automated folder-structure "
                    f"inspection noted: {'; '.join(issues)}. Human review is required to confirm "
                    "folder organization."
                ),
                requires_human_review=True,
                manual_review_action="Inspect the ZIP directory tree to confirm final draft, description, and raw subfolder structure.",
                evidence_items=evidence,
            )

        return _make_draft(
            rule,
            context,
            applicability=applicability,
            applicability_reason=applicability_reason,
            status=RuleComplianceStatus.COMPLIANT,
            severity=FindingSeverity.INFO,
            explanation=(
                f"ZIP submission structure satisfied: uploaded as .zip with a separate raw-files "
                f"subfolder, {len(desc_files)} description/document file(s), and {len(screenshots)} "
                "progress screenshot(s)."
            ),
            requires_human_review=False,
            evidence_items=evidence,
        )

    # 7. Online 3D Animation deliverables
    if rid == "3d_animation_competition.submission_deliverables":
        mp4s = [f for f in _find_mp4_files(context) if not f.is_corrupted]
        models_3d = [f for f in _find_3d_model_files(context) if not f.is_corrupted]
        screenshots = [f for f in _find_screenshot_files(context) if not f.is_corrupted]
        daily_ss = [
            f for f in screenshots
            if "daily" in f.file.original_path.lower() or f.file.deliverable_category == "daily_screenshots"
        ]

        for label, group in (
            ("final_animation_mp4", mp4s),
            ("original_3d_file", models_3d),
            ("screenshots", screenshots[:6]),
        ):
            for f in group:
                evidence.append(
                    EvidenceItemDraft(
                        source_stage="stage1",
                        source_file_id=f.file.id,
                        source_filename=f.final_filename,
                        evidence_type=f"deliverable_{label}",
                        evidence_description=(
                            f"Deliverable '{label}': '{f.final_filename}' "
                            f"(format={f.effective_format}, converted={f.was_converted})."
                        ),
                        rulebook_page=rule.provenance.page,
                    )
                )

        missing_core = []
        if not context.uploaded_as_zip:
            missing_core.append("ZIP folder packaging (.zip)")
        if not mp4s:
            missing_core.append("final animation (.mp4)")
        if not models_3d:
            missing_core.append("original 3D software project file")

        if missing_core:
            return _make_draft(
                rule,
                context,
                applicability=applicability,
                applicability_reason=applicability_reason,
                status=RuleComplianceStatus.VIOLATION,
                severity=FindingSeverity.CRITICAL,
                explanation=(
                    f"Missing mandatory Online 3D Animation deliverable(s): {', '.join(missing_core)}."
                ),
                requires_human_review=True,
                manual_review_action="Confirm missing ZIP, .mp4 animation, or original 3D project file.",
                evidence_items=evidence,
            )

        if len(screenshots) < 3 or not daily_ss:
            return _make_draft(
                rule,
                context,
                applicability=applicability,
                applicability_reason=applicability_reason,
                status=RuleComplianceStatus.MANUAL_REVIEW,
                severity=FindingSeverity.MEDIUM,
                explanation=(
                    f"Core 3D Animation deliverables are present (.zip, {len(mp4s)} .mp4 file(s), "
                    f"{len(models_3d)} 3D project file(s)), with {len(screenshots)} total screenshot(s) "
                    f"({len(daily_ss)} explicitly named as daily screenshots). Human verification is "
                    "required to confirm >=3 work stages and complete daily submission screenshots."
                ),
                requires_human_review=True,
                manual_review_action=(
                    "Verify >=3 distinct work-stage screenshots and all required daily screenshots "
                    "inside the ZIP archive and Google Form logs."
                ),
                evidence_items=evidence,
            )

        return _make_draft(
            rule,
            context,
            applicability=applicability,
            applicability_reason=applicability_reason,
            status=RuleComplianceStatus.MANUAL_REVIEW,
            severity=FindingSeverity.INFO,
            explanation=(
                f"Package contains .zip archive, {len(mp4s)} .mp4 animation(s), {len(models_3d)} "
                f"3D project file(s), {len(screenshots)} progress screenshot(s) (including "
                f"{len(daily_ss)} daily screenshot(s)). Google Form submission channel and daily "
                "cadence still require human verification."
            ),
            requires_human_review=True,
            manual_review_action="Verify daily screenshot count and Google Form submission completeness.",
            evidence_items=evidence,
        )

    # Generic fallback for any other file_format / submission_requirements rule
    return _make_draft(
        rule,
        context,
        applicability=applicability,
        applicability_reason=applicability_reason,
        status=RuleComplianceStatus.MANUAL_REVIEW,
        severity=FindingSeverity.LOW,
        explanation=(
            f"Evaluated {len(context.files)} submission file(s) from Stage 1; manual verification "
            f"is recommended for '{rule.title}'."
        ),
        requires_human_review=True,
        manual_review_action=f"Verify '{rule.title}' against uploaded deliverables.",
        evidence_items=evidence,
    )


def _evaluate_content_restriction_rule(
    rule: CompetitionRule,
    context: EvaluationContext,
    applicability: RuleApplicability,
    applicability_reason: str,
) -> RuleEvaluationDraft:
    """Evaluate content restrictions (word limits, typography, 10s duration, 2D bans, sound)."""
    rid = rule.rule_id
    evidence: list[EvidenceItemDraft] = []

    # Permissive content provisions
    if rule.status == RuleStatus.ALLOWED:
        if rid == "3d_animation_competition.sound_policy":
            for f in _find_mp4_files(context):
                evidence.append(
                    EvidenceItemDraft(
                        source_stage="stage1",
                        source_file_id=f.file.id,
                        source_filename=f.final_filename,
                        evidence_type="video_audio_track_info",
                        evidence_description=(
                            f"Video '{f.final_filename}' has {f.video_audio_streams or 0} audio "
                            "stream(s). Optional sound is permitted (judging is video-only)."
                        ),
                        rulebook_page=rule.provenance.page,
                    )
                )
        return _make_draft(
            rule,
            context,
            applicability=applicability,
            applicability_reason=applicability_reason,
            status=RuleComplianceStatus.COMPLIANT,
            severity=FindingSeverity.INFO,
            explanation=f"Permissive rulebook provision ({rule.title}): {rule.summary}",
            requires_human_review=False,
            evidence_items=evidence,
        )

    # Photoshop Battle 100-word write-up limit (deterministic when PDF readable!)
    if rid == "photoshop_battle.writeup_word_limit":
        max_words = int(rule.parameters.get("max_words", 100))
        pdfs = [f for f in _find_pdf_writeup_files(context) if not f.is_corrupted]
        if not pdfs:
            return _make_draft(
                rule,
                context,
                applicability=applicability,
                applicability_reason=applicability_reason,
                status=RuleComplianceStatus.NOT_VERIFIABLE,
                severity=FindingSeverity.MEDIUM,
                explanation=(
                    "Write-up word limit (100 words including title) could not be verified because "
                    "no readable PDF write-up file was found in the submission."
                ),
                requires_human_review=True,
                manual_review_action="Locate the PDF write-up and verify its word count (max 100 words including title).",
                evidence_items=[
                    EvidenceItemDraft(
                        source_stage="stage1",
                        evidence_type="writeup_pdf_missing",
                        evidence_description="No readable PDF write-up file available for word-count inspection.",
                        rulebook_page=rule.provenance.page,
                    )
                ],
            )

        best_pdf = next((p for p in pdfs if p.pdf_word_count is not None), pdfs[0])
        wc = best_pdf.pdf_word_count
        if wc is None:
            return _make_draft(
                rule,
                context,
                applicability=applicability,
                applicability_reason=applicability_reason,
                status=RuleComplianceStatus.NOT_VERIFIABLE,
                severity=FindingSeverity.LOW,
                explanation=(
                    f"PDF write-up '{best_pdf.final_filename}' is present, but extractable text "
                    "word count was unavailable (may be scanned/raster PDF). Manual word count required."
                ),
                requires_human_review=True,
                manual_review_action=f"Open '{best_pdf.final_filename}' and count words including title (limit: {max_words}).",
                evidence_items=[
                    EvidenceItemDraft(
                        source_stage="stage1",
                        source_file_id=best_pdf.file.id,
                        source_filename=best_pdf.final_filename,
                        evidence_type="pdf_text_unextractable",
                        evidence_description=f"Could not extract text word count from '{best_pdf.final_filename}'.",
                        document_page=1,
                        rulebook_page=rule.provenance.page,
                    )
                ],
            )

        evidence.append(
            EvidenceItemDraft(
                source_stage="stage5" if best_pdf.ai_run else "stage1",
                source_file_id=best_pdf.file.id,
                source_filename=best_pdf.final_filename,
                evidence_type="writeup_word_count",
                evidence_description=(
                    f"Extracted {wc} word(s) from write-up '{best_pdf.final_filename}' "
                    f"(rulebook limit: {max_words} words including title)."
                ),
                technical_details={
                    "word_count": wc,
                    "max_words": max_words,
                    "extra_words": max(0, wc - max_words),
                    "page_count": best_pdf.pdf_page_count,
                },
                document_page=1,
                rulebook_page=rule.provenance.page,
            )
        )

        if wc <= max_words:
            return _make_draft(
                rule,
                context,
                applicability=applicability,
                applicability_reason=applicability_reason,
                status=RuleComplianceStatus.COMPLIANT,
                severity=FindingSeverity.INFO,
                explanation=(
                    f"Write-up '{best_pdf.final_filename}' contains {wc} words, within the "
                    f"{max_words}-word limit (including title)."
                ),
                requires_human_review=False,
                evidence_items=evidence,
            )

        extra = wc - max_words
        return _make_draft(
            rule,
            context,
            applicability=applicability,
            applicability_reason=applicability_reason,
            status=RuleComplianceStatus.VIOLATION,
            severity=FindingSeverity.HIGH,
            explanation=(
                f"Write-up '{best_pdf.final_filename}' contains {wc} words, exceeding the "
                f"{max_words}-word limit by {extra} word(s). Rulebook page 1 Rule 4 specifies "
                "a progressive score deduction of 1 Score Point per 5 extra words."
            ),
            requires_human_review=True,
            manual_review_action=(
                f"Confirm final word count ({wc} words, +{extra} over limit) in '{best_pdf.final_filename}' "
                "before applying the Rule 4 score deduction."
            ),
            evidence_items=evidence,
            observed_numeric_excess=float(extra),
        )

    # Typography prohibition (Photoshop Battle & Online Graphic Design)
    if rid in ("photoshop_battle.no_typography", "graphic_design_competition.no_typography"):
        psd_with_text = [
            f for f in context.files if f.psd_text_layer_count is not None and f.psd_text_layer_count > 0
        ]
        if psd_with_text:
            for f in psd_with_text:
                evidence.append(
                    EvidenceItemDraft(
                        source_stage="stage5",
                        source_file_id=f.file.id,
                        source_filename=f.final_filename,
                        evidence_type="psd_text_layers_detected",
                        evidence_description=(
                            f"PSD file '{f.final_filename}' contains {f.psd_text_layer_count} "
                            "text/type layer(s) in its layer hierarchy."
                        ),
                        technical_details={
                            "text_layer_count": f.psd_text_layer_count,
                            "layer_count": f.psd_layer_count,
                        },
                        rulebook_page=rule.provenance.page,
                    )
                )
            return _make_draft(
                rule,
                context,
                applicability=applicability,
                applicability_reason=applicability_reason,
                status=RuleComplianceStatus.POTENTIAL_VIOLATION,
                severity=FindingSeverity.HIGH,
                explanation=(
                    f"PSD inspection detected text layer(s) in {', '.join(f.final_filename for f in psd_with_text)}. "
                    "Because text layers may be hidden, scratch notes, or visible typography, a "
                    "human evaluator must visually inspect the final artwork."
                ),
                requires_human_review=True,
                manual_review_action="Visually inspect the final artwork and PSD text layers to determine whether prohibited typography appears.",
                evidence_items=evidence,
            )

        return _make_draft(
            rule,
            context,
            applicability=applicability,
            applicability_reason=applicability_reason,
            status=RuleComplianceStatus.MANUAL_REVIEW,
            severity=FindingSeverity.LOW,
            explanation=(
                "No PSD text layers were detected automatically (or no PSD layer tree was parsed), "
                "however rasterized or hand-drawn typography cannot be ruled out without visual "
                "human inspection."
            ),
            requires_human_review=True,
            manual_review_action="Visually inspect the final artwork to verify that no typography is present.",
            evidence_items=[
                EvidenceItemDraft(
                    source_stage="stage1",
                    evidence_type="visual_inspection_required_no_typography",
                    evidence_description="Absence of rasterized typography requires visual human review.",
                    rulebook_page=rule.provenance.page,
                )
            ],
        )

    # 3D Sculpting Battle: 2D artworks not accepted
    if rid == "3d_sculpting_battle.no_2d_artworks":
        models_3d = [f for f in _find_3d_model_files(context) if not f.is_corrupted]
        if models_3d:
            for m in models_3d:
                evidence.append(
                    EvidenceItemDraft(
                        source_stage="stage1",
                        source_file_id=m.file.id,
                        source_filename=m.final_filename,
                        evidence_type="3d_model_file_confirmed",
                        evidence_description=f"3D model file '{m.final_filename}' ({m.effective_format}) confirms a 3D sculpt submission.",
                        rulebook_page=rule.provenance.page,
                    )
                )
            return _make_draft(
                rule,
                context,
                applicability=applicability,
                applicability_reason=applicability_reason,
                status=RuleComplianceStatus.COMPLIANT,
                severity=FindingSeverity.INFO,
                explanation=(
                    f"Submission includes {len(models_3d)} 3D model file(s), consistent with the "
                    "requirement that entries be 3D sculpts rather than 2D artworks."
                ),
                requires_human_review=False,
                evidence_items=evidence,
            )

        return _make_draft(
            rule,
            context,
            applicability=applicability,
            applicability_reason=applicability_reason,
            status=RuleComplianceStatus.POTENTIAL_VIOLATION,
            severity=FindingSeverity.HIGH,
            explanation=(
                "No 3D model file was detected in this 3D Sculpting Battle submission (only 2D "
                "images/documents were found). Human review is required to confirm whether this "
                "is a prohibited 2D artwork submission or an omitted 3D file."
            ),
            requires_human_review=True,
            manual_review_action="Verify whether submitted files are genuine 3D renders with an omitted model or a prohibited 2D artwork.",
            evidence_items=[
                EvidenceItemDraft(
                    source_stage="stage1",
                    evidence_type="no_3d_model_detected",
                    evidence_description="Zero 3D model files identified across all submitted files.",
                    rulebook_page=rule.provenance.page,
                )
            ],
        )

    # 3D Animation 10-second duration & no still renders
    if rid in (
        "3d_animation_competition.animation_duration_10s",
        "3d_animation_competition.clip_length_matches_final",
    ):
        videos = [f for f in context.files if f.file.file_category == "video" and not f.is_corrupted]
        if not videos:
            return _make_draft(
                rule,
                context,
                applicability=applicability,
                applicability_reason=applicability_reason,
                status=RuleComplianceStatus.VIOLATION,
                severity=FindingSeverity.CRITICAL,
                explanation=(
                    "No valid video animation was found in the submission. Rule 1 (page 7) requires "
                    "a 10-second 3D animation and explicitly rejects still images or single-frame renders."
                ),
                requires_human_review=True,
                manual_review_action="Confirm whether a valid 10-second .mp4 animation was omitted.",
                evidence_items=[
                    EvidenceItemDraft(
                        source_stage="stage1",
                        evidence_type="no_video_animation_found",
                        evidence_description="No readable video file found in 3D Animation submission.",
                        rulebook_page=rule.provenance.page,
                    )
                ],
            )

        primary_vid = videos[0]
        dur = primary_vid.video_duration_seconds
        if dur is None:
            return _make_draft(
                rule,
                context,
                applicability=applicability,
                applicability_reason=applicability_reason,
                status=RuleComplianceStatus.NOT_VERIFIABLE,
                severity=FindingSeverity.MEDIUM,
                explanation=(
                    f"Video '{primary_vid.final_filename}' is present, but exact duration could not "
                    "be measured automatically (ffprobe metadata unavailable). Manual playback verification required."
                ),
                requires_human_review=True,
                manual_review_action=f"Verify playback duration of '{primary_vid.final_filename}' equals 10 seconds.",
                evidence_items=[
                    EvidenceItemDraft(
                        source_stage="stage1",
                        source_file_id=primary_vid.file.id,
                        source_filename=primary_vid.final_filename,
                        evidence_type="video_duration_unavailable",
                        evidence_description=f"Duration metadata unavailable for '{primary_vid.final_filename}'.",
                        rulebook_page=rule.provenance.page,
                    )
                ],
            )

        evidence.append(
            EvidenceItemDraft(
                source_stage="stage1",
                source_file_id=primary_vid.file.id,
                source_filename=primary_vid.final_filename,
                evidence_type="video_duration_measured",
                evidence_description=(
                    f"Measured duration of '{primary_vid.final_filename}' is {dur:.2f} seconds "
                    "(rulebook requirement: 10 seconds)."
                ),
                technical_details={"duration_seconds": dur, "required_duration_seconds": 10.0},
                video_timestamp_seconds=dur,
                rulebook_page=rule.provenance.page,
            )
        )

        if 9.5 <= dur <= 10.5:
            return _make_draft(
                rule,
                context,
                applicability=applicability,
                applicability_reason=applicability_reason,
                status=RuleComplianceStatus.COMPLIANT,
                severity=FindingSeverity.INFO,
                explanation=(
                    f"Submitted video '{primary_vid.final_filename}' measures {dur:.2f} seconds, "
                    "matching the 10-second duration requirement."
                ),
                requires_human_review=False,
                evidence_items=evidence,
            )

        deviation = abs(dur - 10.0)
        return _make_draft(
            rule,
            context,
            applicability=applicability,
            applicability_reason=applicability_reason,
            status=(
                RuleComplianceStatus.VIOLATION
                if deviation > 1.0
                else RuleComplianceStatus.POTENTIAL_VIOLATION
            ),
            severity=FindingSeverity.HIGH if deviation > 1.0 else FindingSeverity.MEDIUM,
            explanation=(
                f"Submitted video '{primary_vid.final_filename}' measures {dur:.2f} seconds, "
                f"deviating by {deviation:.2f}s from the required 10-second animation length."
            ),
            requires_human_review=True,
            manual_review_action=(
                f"Review '{primary_vid.final_filename}' ({dur:.2f}s) against the supplied base "
                "clip length (10 seconds)."
            ),
            evidence_items=evidence,
        )

    # 3D Animation base animation retention / camera & motion concept (human visual comparison)
    base_comps = context.organizer_evidence.base_animation_comparisons
    if base_comps:
        primary_base = base_comps[0]
        base_ev_items = [
            EvidenceItemDraft(
                source_stage="organizer_evidence",
                source_filename=primary_base.filename,
                evidence_type="official_base_animation_reference",
                evidence_description=(
                    f"Official base animation '{primary_base.filename}' "
                    f"(id={primary_base.evidence_id}, status={primary_base.verification_status}, "
                    f"SHA-256={primary_base.sha256[:16]}...) linked for side-by-side evaluator "
                    "comparison. Automated comparison covers container metadata only; camera fidelity, "
                    "motion fidelity, and retained 3D features require human visual inspection."
                ),
                technical_details={
                    "organizer_evidence_id": primary_base.evidence_id,
                    "evidence_category": "official_base_animation",
                    "verification_status": primary_base.verification_status,
                    "sha256": primary_base.sha256,
                    "base_video_metadata": primary_base.base_video_metadata,
                    "submitted_video_file_id": primary_base.submitted_video_file_id,
                    "submitted_video_filename": primary_base.submitted_video_filename,
                    "submitted_video_metadata": primary_base.submitted_video_metadata,
                    "factual_comparison": primary_base.factual_comparison,
                    "limitations_notice": primary_base.limitations_notice,
                },
                rulebook_page=rule.provenance.page,
            )
        ]
        delta_note = ""
        dur_delta = primary_base.factual_comparison.get("duration_delta_seconds")
        if dur_delta is not None:
            delta_note = f" Factual duration delta vs base clip: {dur_delta:+.2f}s."
        return _make_draft(
            rule,
            context,
            applicability=applicability,
            applicability_reason=applicability_reason,
            status=RuleComplianceStatus.MANUAL_REVIEW,
            severity=FindingSeverity.MEDIUM,
            explanation=(
                f"Official base animation '{primary_base.filename}' (status={primary_base.verification_status}) "
                f"is available in the comparison workspace.{delta_note} Evaluating '{rule.title}' "
                f"(page {rule.provenance.page}) requires human side-by-side visual comparison — camera "
                "fidelity, motion fidelity, and retained base features are NOT verified automatically."
            ),
            requires_human_review=True,
            manual_review_action=(
                "Open the Base Animation Comparison Workspace to inspect the submitted .mp4 "
                f"alongside '{primary_base.filename}' and verify feature retention, camera path, "
                "and overall motion concept."
            ),
            evidence_items=base_ev_items,
        )

    return _make_draft(
        rule,
        context,
        applicability=applicability,
        applicability_reason=applicability_reason,
        status=RuleComplianceStatus.MANUAL_REVIEW,
        severity=FindingSeverity.MEDIUM,
        explanation=(
            f"Evaluating '{rule.title}' (page {rule.provenance.page}) requires visual comparison "
            "against the organizer-supplied base animation, which has not yet been uploaded in "
            "Organizer Evidence and cannot be performed automatically."
        ),
        requires_human_review=True,
        manual_review_action=(
            "Upload the official base animation in Organizer Evidence and compare the final .mp4 "
            "side-by-side to verify feature retention, camera path, and overall motion concept."
        ),
        evidence_items=[
            EvidenceItemDraft(
                source_stage="rulebook",
                evidence_type="human_visual_comparison_required",
                evidence_description=(
                    f"Rule '{rule.rule_id}' requires side-by-side visual comparison with the official base clip."
                ),
                rulebook_page=rule.provenance.page,
            )
        ],
    )


def _evaluate_software_hardware_rule(
    rule: CompetitionRule,
    context: EvaluationContext,
    applicability: RuleApplicability,
    applicability_reason: str,
) -> RuleEvaluationDraft:
    """Evaluate software version and hardware restrictions."""
    rid = rule.rule_id
    evidence: list[EvidenceItemDraft] = []

    if rule.status == RuleStatus.ALLOWED:
        return _make_draft(
            rule,
            context,
            applicability=applicability,
            applicability_reason=applicability_reason,
            status=RuleComplianceStatus.COMPLIANT,
            severity=FindingSeverity.INFO,
            explanation=f"Permissive software/hardware rule ({rule.title}): {rule.summary}",
            requires_human_review=False,
            evidence_items=[
                EvidenceItemDraft(
                    source_stage="rulebook",
                    evidence_type="permissive_software_rule",
                    evidence_description=rule.provenance.original_text,
                    rulebook_page=rule.provenance.page,
                )
            ],
        )

    # Photoshop Battle: Adobe Photoshop 2022 or prior
    if rid == "photoshop_battle.photoshop_version":
        psds = [
            f
            for f in context.files
            if f.effective_format in ("psd", "psb") or f.file.original_extension.lower() in (".psd", ".psb")
        ]
        post_2022_hits: list[tuple[FileEvidenceSummary, str, int]] = []
        valid_hits: list[tuple[FileEvidenceSummary, str, int]] = []

        for f in psds:
            for tag in f.psd_software_tags:
                m_yr = _PHOTOSHOP_YEAR_RE.search(tag)
                if m_yr:
                    yr = int(m_yr.group(1))
                    (post_2022_hits if yr > 2022 else valid_hits).append((f, tag, yr))
                    continue
                m_cc = _PHOTOSHOP_CC_VER_RE.search(tag)
                if m_cc:
                    major = int(m_cc.group(1))
                    # Photoshop 23.x = 2022; 24.x = 2023; 25.x = 2024; 26.x = 2025
                    inferred_year = 1999 + major if major >= 20 else 2020
                    (post_2022_hits if major > 23 else valid_hits).append((f, tag, inferred_year))

        if post_2022_hits:
            for f, tag, yr in post_2022_hits:
                evidence.append(
                    EvidenceItemDraft(
                        source_stage="stage5",
                        source_file_id=f.file.id,
                        source_filename=f.final_filename,
                        evidence_type="psd_software_version_post_2022",
                        evidence_description=(
                            f"PSD metadata for '{f.final_filename}' lists software tag '{tag}' "
                            f"(estimated year {yr} > 2022)."
                        ),
                        technical_details={"software_tag": tag, "estimated_year": yr},
                        rulebook_page=rule.provenance.page,
                    )
                )
            return _make_draft(
                rule,
                context,
                applicability=applicability,
                applicability_reason=applicability_reason,
                status=RuleComplianceStatus.POTENTIAL_VIOLATION,
                severity=FindingSeverity.HIGH,
                explanation=(
                    f"PSD metadata indicates an Adobe Photoshop version newer than 2022 "
                    f"({', '.join(tag for _, tag, _ in post_2022_hits)}). Human review is required "
                    "to verify the Photoshop version used during the live event."
                ),
                requires_human_review=True,
                manual_review_action="Inspect the PSD file and event screenshots to confirm the Adobe Photoshop version used.",
                evidence_items=evidence,
            )

        if valid_hits:
            for f, tag, yr in valid_hits:
                evidence.append(
                    EvidenceItemDraft(
                        source_stage="stage5",
                        source_file_id=f.file.id,
                        source_filename=f.final_filename,
                        evidence_type="psd_software_version_compliant",
                        evidence_description=(
                            f"PSD metadata for '{f.final_filename}' lists software tag '{tag}' "
                            f"(2022 or prior)."
                        ),
                        technical_details={"software_tag": tag, "estimated_year": yr},
                        rulebook_page=rule.provenance.page,
                    )
                )
            return _make_draft(
                rule,
                context,
                applicability=applicability,
                applicability_reason=applicability_reason,
                status=RuleComplianceStatus.COMPLIANT,
                severity=FindingSeverity.INFO,
                explanation=(
                    f"PSD metadata confirms Adobe Photoshop 2022 or prior ({', '.join(tag for _, tag, _ in valid_hits)})."
                ),
                requires_human_review=False,
                evidence_items=evidence,
            )

        return _make_draft(
            rule,
            context,
            applicability=applicability,
            applicability_reason=applicability_reason,
            status=RuleComplianceStatus.NOT_VERIFIABLE,
            severity=FindingSeverity.LOW,
            explanation=(
                "Adobe Photoshop version could not be determined from PSD metadata tags. "
                "Human review of PSD resources or live-event screenshots is required."
            ),
            requires_human_review=True,
            manual_review_action="Check event-day screenshots or open the PSD in Photoshop to verify version <= 2022.",
            evidence_items=[
                EvidenceItemDraft(
                    source_stage="stage5" if context.stage5_available else "stage1",
                    evidence_type="psd_software_version_unavailable",
                    evidence_description="No Photoshop version string found in parsed PSD metadata.",
                    rulebook_page=rule.provenance.page,
                )
            ],
        )

    # Photoshop Battle prohibited tablets (check metadata for iPad/Android app hints)
    if rid == "photoshop_battle.prohibited_tablets":
        tablet_hits: list[tuple[FileEvidenceSummary, str]] = []
        for f in context.files:
            all_tags = list(f.psd_software_tags)
            if f.ai_run and isinstance(f.ai_run.metadata_json, dict):
                sw = f.ai_run.metadata_json.get("software")
                if sw:
                    all_tags.append(str(sw))
            for tag in all_tags:
                low = tag.lower()
                if any(tok in low for tok in _TABLET_APP_TOKENS):
                    tablet_hits.append((f, tag))
        if tablet_hits:
            for f, tag in tablet_hits:
                evidence.append(
                    EvidenceItemDraft(
                        source_stage="stage5",
                        source_file_id=f.file.id,
                        source_filename=f.final_filename,
                        evidence_type="tablet_software_metadata_hint",
                        evidence_description=f"Metadata tag '{tag}' on '{f.final_filename}' suggests possible iPad/Android tablet software.",
                        rulebook_page=rule.provenance.page,
                    )
                )
            return _make_draft(
                rule,
                context,
                applicability=applicability,
                applicability_reason=applicability_reason,
                status=RuleComplianceStatus.POTENTIAL_VIOLATION,
                severity=FindingSeverity.MEDIUM,
                explanation=(
                    "File metadata contained software indicators associated with iPad/Android tablets. "
                    "Human verification against live-event supervision is required."
                ),
                requires_human_review=True,
                manual_review_action="Confirm hardware used during the live session.",
                evidence_items=evidence,
            )

        return _make_draft(
            rule,
            context,
            applicability=applicability,
            applicability_reason=applicability_reason,
            status=RuleComplianceStatus.NOT_VERIFIABLE,
            severity=FindingSeverity.INFO,
            explanation=(
                "Physical hardware compliance (no iPads or Android tablets) cannot be verified "
                "automatically from uploaded files alone; requires live-event proctor records."
            ),
            requires_human_review=False,
            evidence_items=[
                EvidenceItemDraft(
                    source_stage="rulebook",
                    evidence_type="physical_hardware_not_verifiable",
                    evidence_description="Hardware restriction requires live-venue proctoring rather than file analysis.",
                    rulebook_page=rule.provenance.page,
                )
            ],
        )

    # 3D Sculpting displacement brushes only / generic
    return _make_draft(
        rule,
        context,
        applicability=applicability,
        applicability_reason=applicability_reason,
        status=RuleComplianceStatus.NOT_VERIFIABLE,
        severity=FindingSeverity.LOW,
        explanation=(
            f"Software/tool usage restriction '{rule.title}' (page {rule.provenance.page}) cannot "
            "be verified automatically from exported files alone."
        ),
        requires_human_review=True,
        manual_review_action=f"Verify '{rule.title}' via progress screenshots or direct file inspection.",
        evidence_items=evidence,
    )


def _evaluate_screenshot_rule(
    rule: CompetitionRule,
    context: EvaluationContext,
    applicability: RuleApplicability,
    applicability_reason: str,
) -> RuleEvaluationDraft:
    """Evaluate screenshot cadence, validity windows, counts, and ambiguous delay rules."""
    rid = rule.rule_id
    screenshots = [f for f in _find_screenshot_files(context) if not f.is_corrupted]
    evidence: list[EvidenceItemDraft] = [
        EvidenceItemDraft(
            source_stage="stage1",
            evidence_type="screenshot_inventory_count",
            evidence_description=(
                f"Identified {len(screenshots)} screenshot/work-stage image file(s) inside the "
                "uploaded submission package."
            ),
            technical_details={
                "screenshot_count": len(screenshots),
                "filenames": [f.final_filename for f in screenshots[:20]],
            },
            rulebook_page=rule.provenance.page,
        )
    ]

    # Attach organizer screenshot timestamp records (Category A) when associated with this submission
    org_ss_all = context.organizer_evidence.screenshot_timestamp_records
    org_ss_verified = context.organizer_evidence.verified_screenshot_timestamp_records
    if org_ss_all:
        parent_ids = sorted({r.evidence_id for r in org_ss_all})
        matched_file_count = sum(1 for r in org_ss_all if r.matched_file_id)
        unspecified_tz_count = sum(
            1 for r in org_ss_all if not (r.metadata_json or {}).get("timezone_explicit", False)
        )
        # Compute consecutive timestamp intervals for verified timestamps with explicit timezones
        sorted_verified_ts = sorted(
            [r for r in org_ss_verified if r.official_timestamp is not None],
            key=lambda r: r.official_timestamp,  # type: ignore[arg-type]
        )
        intervals_min: list[float] = []
        for idx in range(1, len(sorted_verified_ts)):
            t_prev = sorted_verified_ts[idx - 1].official_timestamp
            t_curr = sorted_verified_ts[idx].official_timestamp
            if t_prev and t_curr:
                if t_prev.tzinfo is None:
                    t_prev = t_prev.replace(tzinfo=timezone.utc)
                if t_curr.tzinfo is None:
                    t_curr = t_curr.replace(tzinfo=timezone.utc)
                intervals_min.append(round((t_curr - t_prev).total_seconds() / 60.0, 2))

        evidence.append(
            EvidenceItemDraft(
                source_stage="organizer_evidence",
                evidence_type="organizer_screenshot_timestamps",
                evidence_description=(
                    f"Associated {len(org_ss_all)} organizer screenshot timestamp record(s) "
                    f"({len(org_ss_verified)} verified, {matched_file_count} matched to submission files; "
                    f"validator upload time NOT substituted for official timestamps)."
                ),
                technical_details={
                    "organizer_evidence_ids": parent_ids,
                    "total_records": len(org_ss_all),
                    "verified_records": len(org_ss_verified),
                    "matched_file_records": matched_file_count,
                    "unspecified_timezone_records": unspecified_tz_count,
                    "verified_intervals_minutes": intervals_min,
                    "records": [
                        {
                            "record_id": r.id,
                            "evidence_id": r.evidence_id,
                            "screenshot_identifier": r.screenshot_identifier,
                            "matched_file_id": r.matched_file_id,
                            "official_timestamp_raw": r.official_timestamp_raw,
                            "original_timezone": r.original_timezone,
                            "official_timestamp_utc": (
                                r.official_timestamp.isoformat() if r.official_timestamp else None
                            ),
                            "imported_at": r.imported_at.isoformat() if r.imported_at else None,
                            "source_platform": r.source_platform,
                            "verification_status": r.verification_status,
                        }
                        for r in org_ss_all[:30]
                    ],
                },
                rulebook_page=rule.provenance.page,
            )
        )

    # Ambiguous screenshot delay penalty windows (PSB Rule 15, 3DS Rule 14)
    if rule.ambiguity_flag or rule.status == RuleStatus.AMBIGUOUS:
        extra_org = (
            f" {len(org_ss_verified)} verified (of {len(org_ss_all)} associated) organizer screenshot "
            "timestamp record(s) are attached for review, but ambiguous timing boundaries are NOT "
            "automatically resolved."
            if org_ss_all
            else " Additionally, Google Form submission timestamps are external to this archive and require human review."
        )
        return _make_draft(
            rule,
            context,
            applicability=applicability,
            applicability_reason=applicability_reason,
            status=RuleComplianceStatus.MANUAL_REVIEW,
            severity=FindingSeverity.LOW,
            explanation=(
                f"Rulebook ambiguity preserved (page {rule.provenance.page}): "
                f"{rule.ambiguity_reason or rule.summary}{extra_org}"
            ),
            requires_human_review=True,
            manual_review_action=(
                "Inspect organizer Google Form screenshot timestamps and confirm exact 2-minute "
                "delay window boundaries with organizers."
            ),
            evidence_items=evidence,
        )

    # Design Marathon >= 18 screenshots (3 per laptop for 6 participants, >= 3 per project)
    if rid == "design_marathon.screenshot_count":
        min_total = int(rule.parameters.get("min_total_screenshots", 18))
        laptop_ids = set()
        for f in screenshots:
            m = re.search(r"(laptop|member|participant|p)[_\-\s]?(\d+)", f.file.original_path, re.IGNORECASE)
            if m:
                laptop_ids.add(f"{m.group(1).lower()}_{m.group(2)}")

        evidence.append(
            EvidenceItemDraft(
                source_stage="stage1",
                evidence_type="design_marathon_screenshot_breakdown",
                evidence_description=(
                    f"Counted {len(screenshots)} screenshot(s) in archive (rulebook minimum: "
                    f"{min_total} total, 3 per laptop across 6 participants, >=3 per project); "
                    f"distinct laptop/participant path labels detected: {len(laptop_ids)}."
                ),
                technical_details={
                    "screenshot_count": len(screenshots),
                    "min_total_screenshots": min_total,
                    "distinct_laptop_labels": sorted(laptop_ids),
                    "team_size_required": context.competition.team_constraints.participants_per_team_max,
                },
                rulebook_page=rule.provenance.page,
            )
        )

        if len(screenshots) >= min_total and len(laptop_ids) >= 6:
            return _make_draft(
                rule,
                context,
                applicability=applicability,
                applicability_reason=applicability_reason,
                status=RuleComplianceStatus.MANUAL_REVIEW,
                severity=FindingSeverity.INFO,
                explanation=(
                    f"Found {len(screenshots)} screenshots across {len(laptop_ids)} distinct "
                    "laptop/participant labels (meeting the >=18 total and 6-participant indicators). "
                    "Human review is still recommended to verify >=3 screenshots per attempted project."
                ),
                requires_human_review=True,
                manual_review_action="Confirm each of the 6 laptops has >=3 screenshots and every attempted project has >=3 screenshots.",
                evidence_items=evidence,
            )

        if len(screenshots) < min_total:
            return _make_draft(
                rule,
                context,
                applicability=applicability,
                applicability_reason=applicability_reason,
                status=RuleComplianceStatus.POTENTIAL_VIOLATION,
                severity=FindingSeverity.MEDIUM,
                explanation=(
                    f"Only {len(screenshots)} screenshot(s) were automatically identified in the "
                    f"submission package, below the rulebook minimum of {min_total} screenshots per "
                    "IIT (3 per laptop across 6 participants, >=3 per project). Human review is "
                    "required because unlabelled screenshots or separate folders may exist."
                ),
                requires_human_review=True,
                manual_review_action=(
                    f"Verify total screenshot count ({len(screenshots)} found vs {min_total} required), "
                    "6-participant laptop distribution, and per-project coverage."
                ),
                evidence_items=evidence,
            )

        return _make_draft(
            rule,
            context,
            applicability=applicability,
            applicability_reason=applicability_reason,
            status=RuleComplianceStatus.MANUAL_REVIEW,
            severity=FindingSeverity.LOW,
            explanation=(
                f"Total screenshot count ({len(screenshots)}) meets the >= {min_total} threshold, "
                "but per-laptop distribution across 6 participants and per-project counts could not "
                "be established automatically from filenames alone."
            ),
            requires_human_review=True,
            manual_review_action="Verify >=3 screenshots per laptop (6 participants) and >=3 per attempted project.",
            evidence_items=evidence,
        )

    # Google Form interval / daily cadence and capture/submission windows
    if org_ss_verified:
        interval_req = rule.parameters.get("interval_minutes")
        sorted_verified = sorted(
            [r for r in org_ss_verified if r.official_timestamp is not None],
            key=lambda r: r.official_timestamp,  # type: ignore[arg-type]
        )
        gaps_min: list[float] = []
        for idx in range(1, len(sorted_verified)):
            t_prev = sorted_verified[idx - 1].official_timestamp
            t_curr = sorted_verified[idx].official_timestamp
            if t_prev and t_curr:
                if t_prev.tzinfo is None:
                    t_prev = t_prev.replace(tzinfo=timezone.utc)
                if t_curr.tzinfo is None:
                    t_curr = t_curr.replace(tzinfo=timezone.utc)
                gaps_min.append(round((t_curr - t_prev).total_seconds() / 60.0, 2))

        max_gap = max(gaps_min) if gaps_min else None
        # For 30-min cadence rules, clearly large gaps (> interval + 5 min) warrant potential_violation
        if (
            rid in ("photoshop_battle.screenshot_cadence", "3d_sculpting_battle.screenshot_cadence")
            and interval_req
            and max_gap is not None
            and max_gap > float(interval_req) + 5.0
        ):
            return _make_draft(
                rule,
                context,
                applicability=applicability,
                applicability_reason=applicability_reason,
                status=RuleComplianceStatus.POTENTIAL_VIOLATION,
                severity=FindingSeverity.MEDIUM,
                explanation=(
                    f"Verified organizer screenshot timestamps ({len(org_ss_verified)} record(s)) show a "
                    f"maximum interval gap of {max_gap:.1f} minutes, exceeding the {interval_req}-minute "
                    "cadence requirement. Human review is required to confirm whether any grace window, "
                    "event pause, or missing-screenshot bracket applies."
                ),
                requires_human_review=True,
                manual_review_action=(
                    f"Inspect verified screenshot timestamps (max gap {max_gap:.1f} min vs "
                    f"{interval_req} min cadence) and confirm visible full-screen clocks."
                ),
                evidence_items=evidence,
            )

        return _make_draft(
            rule,
            context,
            applicability=applicability,
            applicability_reason=applicability_reason,
            status=RuleComplianceStatus.MANUAL_REVIEW,
            severity=FindingSeverity.INFO,
            explanation=(
                f"{len(org_ss_verified)} verified organizer screenshot timestamp record(s) are "
                f"associated with this submission"
                + (
                    f" (observed inter-screenshot intervals: {gaps_min} min)."
                    if gaps_min
                    else "."
                )
                + " Human review remains required to confirm visible on-screen clock capture windows "
                "and any boundary conditions without auto-resolving ambiguous timing limits."
            ),
            requires_human_review=True,
            manual_review_action=(
                "Verify full-screen clock visibility and exact capture/submission window compliance "
                "using the attached verified organizer screenshot timestamps."
            ),
            evidence_items=evidence,
        )

    if org_ss_all:
        return _make_draft(
            rule,
            context,
            applicability=applicability,
            applicability_reason=applicability_reason,
            status=RuleComplianceStatus.MANUAL_REVIEW,
            severity=FindingSeverity.LOW,
            explanation=(
                f"{len(org_ss_all)} organizer screenshot timestamp record(s) are associated with this "
                "submission, but none are verified yet. Unverified organizer timestamps are NOT treated "
                "as confirmed facts until explicitly verified by an evaluator."
            ),
            requires_human_review=True,
            manual_review_action=(
                "Verify the associated organizer screenshot timestamp records in Organizer Evidence "
                "and rerun compliance evaluation."
            ),
            evidence_items=evidence,
        )

    return _make_draft(
        rule,
        context,
        applicability=applicability,
        applicability_reason=applicability_reason,
        status=RuleComplianceStatus.NOT_VERIFIABLE,
        severity=FindingSeverity.LOW,
        explanation=(
            f"Screenshot cadence/window requirement ('{rule.title}', page {rule.provenance.page}) "
            "relies on external Google Form submission timestamps and visible on-screen clock "
            "verification, which cannot be verified automatically from the archive alone "
            f"({len(screenshots)} screenshot file(s) observed in archive)."
        ),
        requires_human_review=True,
        manual_review_action=(
            "Import organizer Google Form screenshot logs in Organizer Evidence and confirm "
            "full-screen timestamps match the required submission cadence."
        ),
        evidence_items=evidence,
    )


def _evaluate_penalty_rule(
    rule: CompetitionRule,
    context: EvaluationContext,
    applicability: RuleApplicability,
    applicability_reason: str,
) -> RuleEvaluationDraft:
    """Evaluate explicit penalty schedule rules (late submission & missing screenshot schedules)."""
    rid = rule.rule_id
    evidence: list[EvidenceItemDraft] = []

    if rule.ambiguity_flag or rule.status == RuleStatus.AMBIGUOUS:
        amb_evidence = [
            EvidenceItemDraft(
                source_stage="rulebook",
                evidence_type="ambiguous_penalty_schedule",
                evidence_description=rule.ambiguity_reason or rule.provenance.original_text,
                rulebook_page=rule.provenance.page,
            )
        ]
        org_ss_all = context.organizer_evidence.screenshot_timestamp_records
        org_ss_verified = context.organizer_evidence.verified_screenshot_timestamp_records
        if "missing_screenshot" in rid and org_ss_all:
            amb_evidence.append(
                EvidenceItemDraft(
                    source_stage="organizer_evidence",
                    evidence_type="organizer_screenshot_logs_attached",
                    evidence_description=(
                        f"{len(org_ss_all)} organizer screenshot timestamp record(s) "
                        f"({len(org_ss_verified)} verified) are attached for reference, but "
                        "overlapping penalty tier boundaries remain ambiguous and uncomputed."
                    ),
                    technical_details={
                        "organizer_evidence_ids": sorted({r.evidence_id for r in org_ss_all}),
                        "total_records": len(org_ss_all),
                        "verified_records": len(org_ss_verified),
                    },
                    rulebook_page=rule.provenance.page,
                )
            )
        return _make_draft(
            rule,
            context,
            applicability=applicability,
            applicability_reason=applicability_reason,
            status=RuleComplianceStatus.MANUAL_REVIEW,
            severity=FindingSeverity.LOW,
            explanation=(
                f"Rulebook penalty schedule contains a documented ambiguity (page {rule.provenance.page}): "
                f"{rule.ambiguity_reason or rule.summary} No penalty is calculated automatically; "
                "human evaluator review is required if screenshots are confirmed missing."
            ),
            requires_human_review=True,
            manual_review_action=(
                "Confirm missed screenshot count from organizer logs and resolve boundary ambiguity "
                "with organizers before deducting points."
            ),
            evidence_items=amb_evidence,
        )

    if "late_submission" in rid:
        deadline_dt = _parse_rulebook_deadline_ist(context.competition.timing.submission_deadline)
        uploaded_at = context.submission.uploaded_at
        uploaded_utc = (
            (uploaded_at.replace(tzinfo=timezone.utc) if uploaded_at.tzinfo is None else uploaded_at.astimezone(timezone.utc))
            if uploaded_at is not None
            else None
        )

        # Category B: Official competition portal submission timestamps (strictly separated from validator upload & import time!)
        verified_portal_rows = context.organizer_evidence.verified_portal_timestamp_records
        all_portal_rows = context.organizer_evidence.portal_timestamp_records

        if verified_portal_rows:
            portal_rec = verified_portal_rows[-1]
            portal_dt = portal_rec.official_timestamp
            portal_utc = (
                (portal_dt.replace(tzinfo=timezone.utc) if portal_dt.tzinfo is None else portal_dt.astimezone(timezone.utc))
                if portal_dt is not None
                else None
            )

            portal_details: dict[str, Any] = {
                "organizer_evidence_id": portal_rec.evidence_id,
                "timestamp_record_id": portal_rec.id,
                "verification_status": portal_rec.verification_status,
                "official_portal_timestamp_raw": portal_rec.official_timestamp_raw,
                "official_portal_timestamp_utc": portal_utc.isoformat() if portal_utc else None,
                "original_timezone": portal_rec.original_timezone,
                "source_platform": portal_rec.source_platform,
                "source_filename": portal_rec.source_filename,
                "evidence_imported_at": portal_rec.imported_at.isoformat() if portal_rec.imported_at else None,
                "validator_uploaded_at_utc": uploaded_utc.isoformat() if uploaded_utc else None,
                "rulebook_deadline": context.competition.timing.submission_deadline,
            }

            if deadline_dt is None or portal_utc is None:
                evidence.append(
                    EvidenceItemDraft(
                        source_stage="organizer_evidence",
                        source_filename=portal_rec.source_filename,
                        evidence_type="verified_official_portal_timestamp",
                        evidence_description=(
                            f"Verified official portal timestamp '{portal_rec.official_timestamp_raw}' "
                            f"(tz={portal_rec.original_timezone}, platform={portal_rec.source_platform or 'unspecified'}, "
                            f"imported_at={portal_rec.imported_at.isoformat()}, "
                            f"validator_upload={uploaded_utc.isoformat() if uploaded_utc else 'unknown'}). "
                            "Rulebook does not print an exact calendar clock deadline (or timestamp lacks explicit timezone)."
                        ),
                        technical_details=portal_details,
                        rulebook_page=rule.provenance.page,
                    )
                )
                return _make_draft(
                    rule,
                    context,
                    applicability=applicability,
                    applicability_reason=applicability_reason,
                    status=RuleComplianceStatus.MANUAL_REVIEW,
                    severity=FindingSeverity.LOW,
                    explanation=(
                        f"Verified official portal submission timestamp ({portal_rec.official_timestamp_raw}, "
                        f"timezone={portal_rec.original_timezone}) is recorded from '{portal_rec.source_filename}'. "
                        "Because the printed rulebook does not specify an exact calendar clock deadline for this "
                        "event (or timezone was unspecified), a human evaluator must compare it against the "
                        "event-day end clock."
                    ),
                    requires_human_review=True,
                    manual_review_action=(
                        "Compare the verified official portal submission timestamp against the live "
                        "event closing clock to determine whether any late-submission penalty applies."
                    ),
                    evidence_items=evidence,
                )

            deadline_utc = deadline_dt.astimezone(timezone.utc)
            delta_minutes = (portal_utc - deadline_utc).total_seconds() / 60.0
            portal_details["rulebook_deadline_ist"] = deadline_dt.isoformat()
            portal_details["minutes_after_deadline"] = round(delta_minutes, 2)

            evidence.append(
                EvidenceItemDraft(
                    source_stage="organizer_evidence",
                    source_filename=portal_rec.source_filename,
                    evidence_type="verified_official_portal_deadline_comparison",
                    evidence_description=(
                        f"Verified official portal submission timestamp '{portal_rec.official_timestamp_raw}' "
                        f"(UTC: {portal_utc.isoformat()}, tz={portal_rec.original_timezone}, "
                        f"platform={portal_rec.source_platform or 'unspecified'}, "
                        f"imported_at={portal_rec.imported_at.isoformat()}, "
                        f"distinct from validator_upload={uploaded_utc.isoformat() if uploaded_utc else 'unknown'}) "
                        f"compared against rulebook deadline ({deadline_dt.isoformat()}): "
                        + (
                            f"{abs(delta_minutes):.1f} minutes before deadline."
                            if delta_minutes <= 0
                            else f"{delta_minutes:.1f} minutes after deadline."
                        )
                    ),
                    technical_details=portal_details,
                    rulebook_page=rule.provenance.page,
                )
            )

            if delta_minutes <= 0:
                return _make_draft(
                    rule,
                    context,
                    applicability=applicability,
                    applicability_reason=applicability_reason,
                    status=RuleComplianceStatus.COMPLIANT,
                    severity=FindingSeverity.INFO,
                    explanation=(
                        f"Verified official competition portal submission timestamp "
                        f"({portal_rec.official_timestamp_raw}) is {abs(delta_minutes):.1f} minutes "
                        f"prior to the rulebook deadline ({context.competition.timing.submission_deadline}). "
                        "No late-submission penalty applies."
                    ),
                    requires_human_review=False,
                    evidence_items=evidence,
                )

            max_delay = rule.parameters.get("max_accepted_delay_minutes")
            beyond_max = bool(max_delay is not None and delta_minutes > float(max_delay))
            return _make_draft(
                rule,
                context,
                applicability=applicability,
                applicability_reason=applicability_reason,
                status=RuleComplianceStatus.VIOLATION,
                severity=FindingSeverity.CRITICAL if beyond_max else FindingSeverity.HIGH,
                explanation=(
                    f"Verified official competition portal submission timestamp "
                    f"({portal_rec.official_timestamp_raw}) is {delta_minutes:.1f} minutes after the "
                    f"rulebook deadline ({context.competition.timing.submission_deadline})"
                    + (
                        f", exceeding the maximum accepted delay of {max_delay} minutes."
                        if beyond_max
                        else "."
                    )
                    + " (Evaluated using verified official portal timestamp, NOT validator upload time.)"
                ),
                requires_human_review=True,
                manual_review_action=(
                    f"Confirm the {delta_minutes:.1f}-minute late submission recorded in official portal "
                    "evidence before applying the corresponding rulebook penalty tier."
                ),
                evidence_items=evidence,
                observed_numeric_excess=round(delta_minutes, 2),
            )

        if all_portal_rows:
            unver_rec = all_portal_rows[-1]
            evidence.append(
                EvidenceItemDraft(
                    source_stage="organizer_evidence",
                    source_filename=unver_rec.source_filename,
                    evidence_type="unverified_portal_timestamp",
                    evidence_description=(
                        f"Unverified portal submission timestamp '{unver_rec.official_timestamp_raw}' "
                        f"(status={unver_rec.verification_status}, tz={unver_rec.original_timezone}, "
                        f"imported_at={unver_rec.imported_at.isoformat()}, "
                        f"validator_upload={uploaded_utc.isoformat() if uploaded_utc else 'unknown'}). "
                        "Unverified timestamps are NOT treated as confirmed facts."
                    ),
                    technical_details={
                        "organizer_evidence_id": unver_rec.evidence_id,
                        "timestamp_record_id": unver_rec.id,
                        "verification_status": unver_rec.verification_status,
                        "official_portal_timestamp_raw": unver_rec.official_timestamp_raw,
                        "original_timezone": unver_rec.original_timezone,
                        "evidence_imported_at": unver_rec.imported_at.isoformat() if unver_rec.imported_at else None,
                        "validator_uploaded_at_utc": uploaded_utc.isoformat() if uploaded_utc else None,
                    },
                    rulebook_page=rule.provenance.page,
                )
            )
            return _make_draft(
                rule,
                context,
                applicability=applicability,
                applicability_reason=applicability_reason,
                status=RuleComplianceStatus.MANUAL_REVIEW,
                severity=FindingSeverity.MEDIUM,
                explanation=(
                    f"An official portal submission timestamp ({unver_rec.official_timestamp_raw}) is "
                    f"associated with this submission, but its status is '{unver_rec.verification_status}' "
                    "(not yet verified). Verify the evidence in Organizer Evidence and rerun compliance evaluation."
                ),
                requires_human_review=True,
                manual_review_action=(
                    "Verify the imported official portal submission timestamp record before determining "
                    "whether a late-submission penalty applies."
                ),
                evidence_items=evidence,
            )

        if deadline_dt is None or uploaded_at is None:
            return _make_draft(
                rule,
                context,
                applicability=applicability,
                applicability_reason=applicability_reason,
                status=RuleComplianceStatus.NOT_VERIFIABLE,
                severity=FindingSeverity.INFO,
                explanation=(
                    "Late-submission penalty schedule cannot be evaluated automatically because "
                    "the rulebook does not specify an exact calendar deadline timestamp for this "
                    "event (or upload timestamp is unavailable)."
                ),
                requires_human_review=True,
                manual_review_action="Verify official submission timestamp against the event-day deadline.",
                evidence_items=[
                    EvidenceItemDraft(
                        source_stage="submission",
                        evidence_type="deadline_unspecified",
                        evidence_description=(
                            f"Rulebook deadline: {context.competition.timing.submission_deadline or 'unspecified'}; "
                            f"validator upload time: {uploaded_at.isoformat() if uploaded_at else 'unknown'}."
                        ),
                        rulebook_page=rule.provenance.page,
                    )
                ],
            )

        if uploaded_at.tzinfo is None:
            uploaded_utc = uploaded_at.replace(tzinfo=timezone.utc)
        else:
            uploaded_utc = uploaded_at.astimezone(timezone.utc)
        deadline_utc = deadline_dt.astimezone(timezone.utc)
        delta_minutes = (uploaded_utc - deadline_utc).total_seconds() / 60.0

        evidence.append(
            EvidenceItemDraft(
                source_stage="submission",
                evidence_type="submission_deadline_comparison",
                evidence_description=(
                    f"Validator upload timestamp ({uploaded_utc.isoformat()}) compared against "
                    f"rulebook deadline ({deadline_dt.isoformat()}): "
                    + (
                        f"{abs(delta_minutes):.1f} minutes before deadline."
                        if delta_minutes <= 0
                        else f"{delta_minutes:.1f} minutes after deadline."
                    )
                ),
                technical_details={
                    "uploaded_at_utc": uploaded_utc.isoformat(),
                    "rulebook_deadline_ist": deadline_dt.isoformat(),
                    "minutes_after_deadline": round(delta_minutes, 2),
                },
                rulebook_page=rule.provenance.page,
            )
        )

        if delta_minutes <= 0:
            return _make_draft(
                rule,
                context,
                applicability=applicability,
                applicability_reason=applicability_reason,
                status=RuleComplianceStatus.COMPLIANT,
                severity=FindingSeverity.INFO,
                explanation=(
                    f"Validator upload timestamp ({uploaded_utc.isoformat()}) is prior to the "
                    f"printed deadline ({context.competition.timing.submission_deadline}). "
                    "No late-submission penalty is indicated (verify against official portal timestamp if different)."
                ),
                requires_human_review=False,
                evidence_items=evidence,
            )

        return _make_draft(
            rule,
            context,
            applicability=applicability,
            applicability_reason=applicability_reason,
            status=RuleComplianceStatus.POTENTIAL_VIOLATION,
            severity=FindingSeverity.HIGH,
            explanation=(
                f"Validator upload timestamp is {delta_minutes:.1f} minutes after the printed "
                f"deadline ({context.competition.timing.submission_deadline}). Because validator "
                "upload time may differ from the official portal submission timestamp, a human "
                "evaluator must confirm lateness before applying any Rulebook penalty."
            ),
            requires_human_review=True,
            manual_review_action=(
                "Verify the official competition portal submission timestamp before applying the "
                "late-submission penalty schedule."
            ),
            evidence_items=evidence,
            observed_numeric_excess=round(delta_minutes, 2),
        )

    # Missing screenshot penalties (unambiguous schedules in PSB & 3DS)
    org_ss_verified = context.organizer_evidence.verified_screenshot_timestamp_records
    org_ss_all = context.organizer_evidence.screenshot_timestamp_records
    if org_ss_verified:
        duration_hours = context.competition.timing.duration_hours
        expected_slots = int(duration_hours * 2) if duration_hours else None  # 30-min cadence
        miss_ev = [
            EvidenceItemDraft(
                source_stage="organizer_evidence",
                evidence_type="verified_organizer_screenshot_logs",
                evidence_description=(
                    f"{len(org_ss_verified)} verified organizer screenshot timestamp record(s) "
                    "are associated with this submission"
                    + (
                        f" (expected ~{expected_slots} slots over {duration_hours:.0f}h at 30-min cadence)."
                        if expected_slots
                        else "."
                    )
                ),
                technical_details={
                    "organizer_evidence_ids": sorted({r.evidence_id for r in org_ss_verified}),
                    "verified_screenshot_count": len(org_ss_verified),
                    "expected_slots_estimate": expected_slots,
                },
                rulebook_page=rule.provenance.page,
            )
        ]
        if expected_slots is not None and len(org_ss_verified) >= expected_slots:
            return _make_draft(
                rule,
                context,
                applicability=applicability,
                applicability_reason=applicability_reason,
                status=RuleComplianceStatus.COMPLIANT,
                severity=FindingSeverity.INFO,
                explanation=(
                    f"Verified organizer screenshot logs record {len(org_ss_verified)} screenshot(s), "
                    f"meeting the expected {expected_slots} 30-minute slots across the "
                    f"{duration_hours:.0f}-hour competition. No missing-screenshot penalty indicated."
                ),
                requires_human_review=False,
                evidence_items=miss_ev,
            )
        return _make_draft(
            rule,
            context,
            applicability=applicability,
            applicability_reason=applicability_reason,
            status=RuleComplianceStatus.MANUAL_REVIEW,
            severity=FindingSeverity.MEDIUM,
            explanation=(
                f"Verified organizer screenshot logs contain {len(org_ss_verified)} record(s)"
                + (
                    f" (compared to ~{expected_slots} expected 30-minute slots over {duration_hours:.0f}h)."
                    if expected_slots
                    else "."
                )
                + " Human evaluator confirmation is required before computing missing-screenshot brackets."
            ),
            requires_human_review=True,
            manual_review_action=(
                "Confirm total expected screenshot slots for the event and verify whether any "
                "3-screenshot penalty bracket applies."
            ),
            evidence_items=miss_ev,
        )

    if org_ss_all:
        return _make_draft(
            rule,
            context,
            applicability=applicability,
            applicability_reason=applicability_reason,
            status=RuleComplianceStatus.MANUAL_REVIEW,
            severity=FindingSeverity.LOW,
            explanation=(
                f"{len(org_ss_all)} organizer screenshot timestamp record(s) are associated, but "
                "none have been verified yet. Unverified records are not used to compute penalties."
            ),
            requires_human_review=True,
            manual_review_action="Verify organizer screenshot logs in Organizer Evidence before evaluating missing-screenshot penalties.",
            evidence_items=[
                EvidenceItemDraft(
                    source_stage="organizer_evidence",
                    evidence_type="unverified_organizer_screenshot_logs",
                    evidence_description=f"{len(org_ss_all)} unverified organizer screenshot timestamp record(s) present.",
                    technical_details={
                        "organizer_evidence_ids": sorted({r.evidence_id for r in org_ss_all}),
                        "total_records": len(org_ss_all),
                    },
                    rulebook_page=rule.provenance.page,
                )
            ],
        )

    return _make_draft(
        rule,
        context,
        applicability=applicability,
        applicability_reason=applicability_reason,
        status=RuleComplianceStatus.NOT_VERIFIABLE,
        severity=FindingSeverity.INFO,
        explanation=(
            "Missing screenshot penalties depend on organizer Google Form logs confirming whether "
            "any scheduled screenshots were missed; cannot be computed automatically."
        ),
        requires_human_review=True,
        manual_review_action="Import organizer Google Form screenshot logs in Organizer Evidence to determine if any missing-screenshot penalty applies.",
        evidence_items=[
            EvidenceItemDraft(
                source_stage="rulebook",
                evidence_type="external_screenshot_logs_required",
                evidence_description="Organizer Google Form screenshot logs are required to evaluate missing-screenshot penalties.",
                rulebook_page=rule.provenance.page,
            )
        ],
    )


def _evaluate_event_or_judging_rule(
    rule: CompetitionRule,
    context: EvaluationContext,
    applicability: RuleApplicability,
    applicability_reason: str,
) -> RuleEvaluationDraft:
    """Evaluate event details, project categories, and judging provisions."""
    if applicability == RuleApplicability.NOT_APPLICABLE:
        return _make_draft(
            rule,
            context,
            applicability=applicability,
            applicability_reason=applicability_reason,
            status=RuleComplianceStatus.NOT_APPLICABLE,
            severity=FindingSeverity.INFO,
            explanation=applicability_reason,
            requires_human_review=False,
            evidence_items=[
                EvidenceItemDraft(
                    source_stage="rulebook",
                    evidence_type="event_operations_provision",
                    evidence_description=f"Rulebook page {rule.provenance.page}: {rule.provenance.original_text}",
                    rulebook_page=rule.provenance.page,
                )
            ],
        )

    if rule.rule_id == "design_marathon.project_categories":
        return _make_draft(
            rule,
            context,
            applicability=applicability,
            applicability_reason=applicability_reason,
            status=RuleComplianceStatus.MANUAL_REVIEW,
            severity=FindingSeverity.INFO,
            explanation=(
                "Design Marathon permits 10 project categories (Poster making, UI/UX, Logo, Comic, "
                "Sculpting, Promo video, Product Design, Graphic Design, AR, Branding). Human "
                "evaluators verify that submitted projects match the disclosed problem statements."
            ),
            requires_human_review=True,
            manual_review_action="Confirm submitted project deliverables correspond to the disclosed Design Marathon problem statements.",
            evidence_items=[
                EvidenceItemDraft(
                    source_stage="rulebook",
                    evidence_type="project_categories_reference",
                    evidence_description=rule.provenance.original_text,
                    rulebook_page=rule.provenance.page,
                )
            ],
        )

    return _make_draft(
        rule,
        context,
        applicability=applicability,
        applicability_reason=applicability_reason,
        status=RuleComplianceStatus.NOT_VERIFIABLE,
        severity=FindingSeverity.INFO,
        explanation=(
            f"Rule '{rule.title}' (page {rule.provenance.page}) cannot be verified automatically "
            "from submission files alone."
        ),
        requires_human_review=False,
        evidence_items=[
            EvidenceItemDraft(
                source_stage="rulebook",
                evidence_type="non_automatable_event_rule",
                evidence_description=rule.provenance.original_text,
                rulebook_page=rule.provenance.page,
            )
        ],
    )


class ComplianceRuleRegistry:
    """
    Common, competition-agnostic rule-evaluation dispatcher driven by the centralized
    Itch 2 CompetitionConfig and CompetitionRule definitions.
    """

    def evaluate_rule(
        self,
        rule: CompetitionRule,
        context: EvaluationContext,
    ) -> RuleEvaluationDraft:
        applicability, app_reason = determine_rule_applicability(rule, context)

        if applicability == RuleApplicability.NOT_APPLICABLE:
            return _evaluate_event_or_judging_rule(rule, context, applicability, app_reason)

        if rule.category == RuleCategory.AI_POLICY:
            return _evaluate_ai_policy_rule(rule, context, applicability, app_reason)

        if rule.category in (
            RuleCategory.EXTERNAL_ASSETS,
            RuleCategory.PLAGIARISM_AND_INTEGRITY,
        ):
            return _evaluate_external_assets_or_plagiarism_rule(
                rule, context, applicability, app_reason
            )

        if rule.category == RuleCategory.FILE_NAMING:
            return _evaluate_naming_rule(rule, context, applicability, app_reason)

        if rule.category in (
            RuleCategory.FILE_FORMAT,
            RuleCategory.SUBMISSION_REQUIREMENTS,
        ):
            return _evaluate_file_format_or_deliverable_rule(
                rule, context, applicability, app_reason
            )

        if rule.category in (
            RuleCategory.CONTENT_RESTRICTION,
            RuleCategory.TIMING_AND_DEADLINE,
        ):
            return _evaluate_content_restriction_rule(rule, context, applicability, app_reason)

        if rule.category == RuleCategory.SOFTWARE_HARDWARE:
            return _evaluate_software_hardware_rule(rule, context, applicability, app_reason)

        if rule.category == RuleCategory.SCREENSHOT_REQUIREMENTS:
            return _evaluate_screenshot_rule(rule, context, applicability, app_reason)

        if rule.category == RuleCategory.PENALTIES:
            return _evaluate_penalty_rule(rule, context, applicability, app_reason)

        return _evaluate_event_or_judging_rule(rule, context, applicability, app_reason)

    def evaluate_all(self, context: EvaluationContext) -> list[RuleEvaluationDraft]:
        """Evaluate every rule registered for the submission's competition without skipping any."""
        return [
            self.evaluate_rule(rule, context) for rule in context.competition.rules
        ]
