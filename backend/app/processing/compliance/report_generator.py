from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

from app.models.compliance import (
    ComplianceEvaluationRun,
    ComplianceEvidence,
    HumanReview,
    RuleComplianceStatus,
    RuleEvaluation,
)
from app.processing.compliance.base import (
    COMPLIANCE_JSON_REPORT_FILENAME,
    COMPLIANCE_PDF_REPORT_FILENAME,
    EvaluationContext,
    MANDATORY_REPORT_DISCLAIMER,
)


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt else None


def build_compliance_report_json(
    *,
    context: EvaluationContext,
    run: ComplianceEvaluationRun,
    rule_evaluations: list[RuleEvaluation],
    evidence_by_rule_eval_id: dict[str, list[ComplianceEvidence]],
    reviews_by_rule_eval_id: dict[str, list[HumanReview]],
) -> dict[str, Any]:
    """
    Construct the comprehensive 10-section Final Submission Compliance Report
    in machine-readable JSON audit format (stored alongside the formatted PDF).
    Never exposes internal filesystem paths or secrets.
    """
    generated_at = datetime.now(timezone.utc)
    submission = context.submission
    comp = context.competition
    iit_status = "TEMPORARY" if context.iit_assignment.is_temporary else "CONFIRMED"

    # Build quick lookup from file_id -> related rule IDs & statuses
    file_to_rules: dict[str, list[dict[str, Any]]] = {}
    for reval in rule_evaluations:
        for fid in reval.related_file_ids_json or []:
            file_to_rules.setdefault(fid, []).append(
                {
                    "rule_id": reval.rule_id,
                    "rule_title": reval.rule_title,
                    "compliance_status": reval.compliance_status,
                    "rulebook_page": reval.rulebook_page,
                }
            )

    # Section 1 — Submission Overview
    section_1_overview = {
        "submission_id": submission.id,
        "competition_id": comp.competition_id,
        "competition_name": comp.display_name,
        "event_code": context.event_code,
        "iit_code": context.iit_assignment.iit_code,
        "iit_code_status": iit_status,
        "iit_code_note": context.iit_assignment.note,
        "original_upload_filename": submission.original_filename,
        "upload_mode": submission.upload_mode,
        "submitted_at": _iso(submission.uploaded_at),
        "uploaded_files_count": len(context.files),
        "processing_completion_status": {
            "stage1_status": submission.status,
            "stage2_status": context.stage2_run.status if context.stage2_run else "not_run",
            "stage5_status": context.stage5_run.status if context.stage5_run else "not_run",
            "compliance_evaluation_status": run.evaluation_status,
            "compliance_run_id": run.id,
            "compliance_run_number": run.run_number,
        },
        "report_generated_at": generated_at.isoformat(),
    }

    # Build key observations for Section 2
    key_observations: list[str] = [run.overall_status_reason]
    if context.iit_assignment.is_temporary:
        key_observations.append(
            f"IIT code '{context.iit_assignment.iit_code}' is explicitly labelled TEMPORARY for "
            f"{comp.display_name} and is not treated as a compliance violation."
        )
    if context.partial_warnings:
        key_observations.extend(context.partial_warnings)

    # Section 2 — Executive Summary
    section_2_executive_summary = {
        "overall_compliance_status": run.overall_status,
        "overall_status_reason": run.overall_status_reason,
        "counts": {
            "total_rules_in_competition": run.total_rules_in_competition,
            "total_applicable_rules": run.total_applicable_rules,
            "compliant_rules": run.compliant_rules,
            "confirmed_violations": run.confirmed_violations,
            "potential_violations": run.potential_violations,
            "manual_review_findings": run.manual_review_findings,
            "not_verifiable_rules": run.not_verifiable_rules,
            "not_applicable_rules": run.not_applicable_rules,
            "rules_requiring_human_review": run.rules_requiring_human_review,
        },
        "scoring_methodology": (run.metadata_json or {}).get("scoring_methodology", {}),
        "most_important_observations": key_observations,
    }

    # Section 3 — Deliverable and File Validation
    section_3_files: list[dict[str, Any]] = []
    for fsum in context.files:
        sf = fsum.file
        rop = fsum.rename_op
        ar = fsum.ai_run
        section_3_files.append(
            {
                "file_id": sf.id,
                "original_filename": sf.original_filename,
                "original_relative_path": sf.original_path,
                "final_processed_filename": fsum.final_filename,
                "file_type": fsum.effective_format or sf.detected_format,
                "file_category": sf.file_category,
                "deliverable_category": sf.deliverable_category,
                "stage1_result": {
                    "detection_status": sf.detection_status,
                    "rule_policy_status": sf.rule_policy_status,
                    "processing_status": sf.processing_status,
                    "action_taken": sf.action_taken,
                    "was_converted": fsum.was_converted,
                    "conversion_failed": fsum.conversion_failed,
                    "reason": sf.reason,
                },
                "stage2_naming_result": (
                    {
                        "status": rop.status,
                        "expected_prefix": rop.expected_prefix,
                        "final_filename": rop.final_filename,
                        "was_already_compliant": rop.was_already_compliant,
                        "rename_occurred": rop.rename_occurred,
                        "collision_detected": rop.collision_detected,
                        "reason": rop.reason,
                    }
                    if rop
                    else {"status": "not_available"}
                ),
                "stage2_image_sources": {
                    "extracted_images_count": len(fsum.extracted_images),
                    "search_provider": (
                        fsum.search_jobs[0].search_provider
                        if fsum.search_jobs
                        else (context.stage2_run.search_provider if context.stage2_run else None)
                    ),
                    "high_confidence_matches_count": len(fsum.high_confidence_matches),
                    "primary_matches_count": len(fsum.high_confidence_matches),
                    "no_matches_found": bool(
                        any(j.search_status == "no_reliable_match" for j in fsum.search_jobs)
                        and not fsum.high_confidence_matches
                    ),
                    "matched_domains": sorted(
                        {c.domain for _, _, c in fsum.high_confidence_matches if c.domain}
                    ),
                    "source_page_urls": list(
                        dict.fromkeys(
                            c.source_page_url
                            for _, _, c in fsum.high_confidence_matches
                            if c.source_page_url
                        )
                    ),
                    "primary_source_matches": [
                        {
                            "extracted_image_id": img.id,
                            "image_location": img.image_location,
                            "rank": c.rank,
                            "source_page_url": c.source_page_url,
                            "matched_image_url": c.matched_image_url,
                            "matching_image_urls": list(
                                (c.evidence_json or {}).get("matching_images")
                                or ([c.matched_image_url] if c.matched_image_url else [])
                            ),
                            "page_title": c.page_title,
                            "domain": c.domain,
                            "match_type": c.match_type,
                            "search_provider": job.search_provider,
                            "similarity_score": (
                                None
                                if job.search_provider == "copyseeker"
                                or (c.evidence_json or {}).get("confidence_applicable") is False
                                else c.similarity_score
                            ),
                        }
                        for img, job, c in fsum.high_confidence_matches
                        if c.source_page_url
                    ],
                },
                "stage5_assessment_result": (
                    {
                        "assessment_status": ar.assessment_status,
                        "engine_used": ar.engine_used,
                        "overall_score": ar.overall_score,
                        "classification": ar.classification,
                        "red_flag": ar.red_flag,
                        "is_calibrated_probability": ar.is_calibrated_probability,
                        "summary_message": ar.summary_message,
                    }
                    if ar
                    else {"assessment_status": "not_available"}
                ),
                "related_compliance_findings": file_to_rules.get(sf.id, []),
            }
        )

    # Section 4 — Rule-by-Rule Compliance (grouped & ordered)
    section_4_rules: list[dict[str, Any]] = []
    section_5_confirmed_violations: list[dict[str, Any]] = []
    section_6_potential_and_warnings: list[dict[str, Any]] = []
    section_7_manual_review_checklist: list[dict[str, Any]] = []
    section_8_unverified: list[dict[str, Any]] = []
    section_9_penalties: list[dict[str, Any]] = []
    seen_penalty_keys: set[tuple[str, str]] = set()

    for reval in rule_evaluations:
        evs = evidence_by_rule_eval_id.get(reval.id, [])
        revs = reviews_by_rule_eval_id.get(reval.id, [])

        ev_payload = [
            {
                "evidence_id": e.id,
                "source_stage": e.source_stage,
                "source_file_id": e.source_file_id,
                "source_filename": e.source_filename,
                "evidence_type": e.evidence_type,
                "evidence_description": e.evidence_description,
                "document_page": e.document_page,
                "video_timestamp_seconds": e.video_timestamp_seconds,
                "rulebook_page": e.rulebook_page,
                "technical_details": e.technical_details_json or {},
            }
            for e in evs
        ]

        rev_payload = [
            {
                "review_id": r.id,
                "reviewer_decision": r.reviewer_decision,
                "previous_decision": r.previous_decision,
                "reviewer_note": r.reviewer_note,
                "automated_status_snapshot": r.automated_status_snapshot,
                "reviewed_at": _iso(r.reviewed_at),
            }
            for r in revs
        ]

        penalty_obj = (
            {
                "penalty_id": reval.penalty_id,
                "penalty_name": reval.penalty_name,
                "penalty_wording": reval.penalty_wording,
                "penalty_page": reval.penalty_page,
                "penalty_condition": reval.penalty_condition,
                "details": reval.penalty_details_json or {},
            }
            if reval.penalty_id
            else None
        )

        related_filenames = [
            context.files_by_id[fid].final_filename
            for fid in (reval.related_file_ids_json or [])
            if fid in context.files_by_id
        ]

        org_ev_ids: list[str] = []
        for e in evs:
            if e.source_stage == "organizer_evidence":
                td = e.technical_details_json or {}
                if td.get("organizer_evidence_id"):
                    org_ev_ids.append(str(td["organizer_evidence_id"]))
                for oid in td.get("organizer_evidence_ids") or []:
                    if oid:
                        org_ev_ids.append(str(oid))
        org_ev_ids = sorted(set(org_ev_ids))
        used_organizer_evidence = any(e.source_stage == "organizer_evidence" for e in evs)

        entry = {
            "rule_evaluation_id": reval.id,
            "rule_id": reval.rule_id,
            "rule_title": reval.rule_title,
            "rule_category": reval.rule_category,
            "rule_policy_status": reval.rule_policy_status,
            "rulebook_page": reval.rulebook_page,
            "rule_number": reval.rule_number,
            "original_wording": reval.original_wording,
            "interpretation": reval.interpretation,
            "applicability": reval.applicability,
            "applicability_reason": reval.applicability_reason,
            "compliance_status": reval.compliance_status,
            "severity": reval.severity,
            "explanation": reval.explanation,
            "is_ambiguous": reval.is_ambiguous,
            "ambiguity_notes": reval.ambiguity_notes,
            "conflicting_rule_ids": reval.conflicting_rule_ids_json or [],
            "requires_human_review": reval.requires_human_review,
            "manual_review_action": reval.manual_review_action,
            "related_file_ids": reval.related_file_ids_json or [],
            "related_filenames": related_filenames,
            "related_stages": reval.related_stages_json or [],
            "used_organizer_evidence": used_organizer_evidence,
            "organizer_evidence_ids": org_ev_ids,
            "evidence": ev_payload,
            "penalty": penalty_obj,
            "human_review": {
                "latest_decision": reval.latest_review_decision,
                "history": rev_payload,
            },
            "evaluated_at": _iso(reval.evaluated_at),
        }
        section_4_rules.append(entry)

        # Section 5 — Confirmed violations
        if reval.compliance_status == RuleComplianceStatus.VIOLATION.value:
            section_5_confirmed_violations.append(
                {
                    "rule_id": reval.rule_id,
                    "rule_title": reval.rule_title,
                    "rulebook_page": reval.rulebook_page,
                    "original_wording": reval.original_wording,
                    "what_was_violated": reval.explanation,
                    "affected_files": related_filenames,
                    "supporting_evidence": [e["evidence_description"] for e in ev_payload],
                    "specified_penalty": penalty_obj,
                }
            )

        # Section 6 — Potential violations and warnings
        if reval.compliance_status == RuleComplianceStatus.POTENTIAL_VIOLATION.value:
            matched_source_urls = list(
                dict.fromkeys(
                    e["technical_details"]["source_page_url"]
                    for e in ev_payload
                    if e["evidence_type"]
                    in ("reverse_image_high_confidence_match", "reverse_image_source_match")
                    and isinstance(e.get("technical_details"), dict)
                    and e["technical_details"].get("source_page_url")
                )
            )
            section_6_potential_and_warnings.append(
                {
                    "rule_id": reval.rule_id,
                    "rule_title": reval.rule_title,
                    "rulebook_page": reval.rulebook_page,
                    "compliance_status": reval.compliance_status,
                    "distinction_note": "Potential violation / warning only — NOT an established rule violation without human review.",
                    "explanation": reval.explanation,
                    "affected_files": related_filenames,
                    "supporting_evidence": [e["evidence_description"] for e in ev_payload],
                    "matched_source_urls": matched_source_urls,
                    "specified_penalty_reference": penalty_obj,
                }
            )

        # Section 7 — Manual review checklist
        if reval.requires_human_review or reval.compliance_status == RuleComplianceStatus.MANUAL_REVIEW.value:
            review_source_urls = list(
                dict.fromkeys(
                    e["technical_details"]["source_page_url"]
                    for e in ev_payload
                    if e["evidence_type"]
                    in ("reverse_image_high_confidence_match", "reverse_image_source_match")
                    and isinstance(e.get("technical_details"), dict)
                    and e["technical_details"].get("source_page_url")
                )
            )
            section_7_manual_review_checklist.append(
                {
                    "rule_id": reval.rule_id,
                    "rule_title": reval.rule_title,
                    "rulebook_page": reval.rulebook_page,
                    "automated_status": reval.compliance_status,
                    "latest_human_decision": reval.latest_review_decision,
                    "what_to_inspect": reval.manual_review_action or f"Inspect evidence for '{reval.rule_title}'.",
                    "why_automation_could_not_decide": reval.ambiguity_notes or reval.explanation,
                    "relevant_files": related_filenames,
                    "matched_source_urls": review_source_urls,
                    "is_ambiguous": reval.is_ambiguous,
                }
            )

        # Section 8 — Unverified and unsupported requirements
        if reval.compliance_status == RuleComplianceStatus.NOT_VERIFIABLE.value or reval.is_ambiguous:
            section_8_unverified.append(
                {
                    "rule_id": reval.rule_id,
                    "rule_title": reval.rule_title,
                    "rulebook_page": reval.rulebook_page,
                    "compliance_status": reval.compliance_status,
                    "reason": reval.ambiguity_notes if reval.is_ambiguous else reval.explanation,
                }
            )

        # Section 9 — Penalties explicitly supported by the rulebook
        if penalty_obj is not None:
            key = (reval.penalty_id or "", reval.rule_id)
            if key not in seen_penalty_keys:
                seen_penalty_keys.add(key)
                section_9_penalties.append(
                    {
                        "rule_id": reval.rule_id,
                        "rule_title": reval.rule_title,
                        "finding_status": reval.compliance_status,
                        **penalty_obj,
                    }
                )

    # Also include unsupported proprietary files in Section 8
    unsupported_files_notes = [
        {
            "file_id": f.file.id,
            "filename": f.final_filename,
            "format": f.effective_format or f.file.original_extension,
            "reason": (
                "Proprietary 3D/design format cannot be parsed safely by automated tools; "
                "requires native software review by human evaluators."
            ),
        }
        for f in context.files
        if f.three_d_is_unsupported_proprietary
        or (f.ai_run and f.ai_run.assessment_status == "not_assessable")
    ]

    # Section 10 — Methodology and Disclaimer
    section_10_methodology = {
        "automated_stages_used": [
            {
                "stage": "Stage 1",
                "name": "File Format Validation & Conversion",
                "available": context.stage1_available,
            },
            {
                "stage": "Stage 2",
                "name": "Naming Convention Validation & Image-Source Discovery",
                "available": context.stage2_available,
            },
            {
                "stage": "Stage 5",
                "name": "Multimodal AI-Generation Assessment",
                "available": context.stage5_available,
            },
            {
                "stage": "Itch 6",
                "name": "Rule-Based Compliance Evaluation & Reporting",
                "available": True,
            },
            {
                "stage": "Itch 7",
                "name": "Organizer Evidence Integration & Human Review Operations",
                "available": True,
            },
        ],
        "evidence_sources_considered": [
            "Centralized Digital Arts Cup Official Rulebook Registry (86 rules across 5 competitions)",
            "Stage 1 magic-signature inspection, deliverable classification, integrity, and conversion logs",
            "Stage 2 naming convention audit and reverse-image-search candidate records",
            "Stage 5 multimodal forensic, provenance, structural, and document/video/3D assessment metrics",
            "Itch 7 organizer-provided evidence (official timestamps, alpha-map proofs, official stock packs, base animations, manual evaluator uploads)",
        ],
        "ai_assessment_limitations": [
            "Stage 5 composite heuristic indicators are not statistically calibrated probabilities.",
            "A score >70% creates a red flag requiring human review and NEVER proves AI generation.",
            "A low AI indicator score NEVER proves that content is human-created.",
            "Proprietary formats (e.g., .zpr, .ztl, .c4d, .ma, .mb, .nom, .psb) are not assessable.",
        ],
        "reverse_image_search_limitations": [
            "An online image match does not automatically establish an external-asset or plagiarism violation.",
            "Matches may correspond to official stock packs, permitted references, or substantially modified work.",
            "Absence of an online match does not prove originality nor indicate AI generation.",
            "External search providers may be unconfigured, rate-limited, or unavailable.",
        ],
        "unverified_requirements_count": len(section_8_unverified),
        "human_review_requirement": (
            "Human evaluators retain final authority over all rule violations, penalty applications, "
            "disqualification decisions, and ambiguous rulebook clauses."
        ),
        "mandatory_disclaimer": MANDATORY_REPORT_DISCLAIMER,
    }

    # Organizer Evidence Provenance (Itch 7) — never exposes internal filesystem paths
    rules_using_org_evidence = [
        {
            "rule_id": r["rule_id"],
            "rule_title": r["rule_title"],
            "compliance_status": r["compliance_status"],
            "organizer_evidence_ids": r["organizer_evidence_ids"],
        }
        for r in section_4_rules
        if r.get("used_organizer_evidence")
    ]
    org_ctx = context.organizer_evidence
    organizer_evidence_provenance = {
        "total_linked_evidence": len(org_ctx.evidence_items),
        "verified_evidence_count": sum(
            1 for e in org_ctx.evidence_items if e.verification_status == "verified"
        ),
        "unmatched_competition_evidence_count": org_ctx.unmatched_competition_evidence_count,
        "unmatched_competition_timestamp_records_count": org_ctx.unmatched_competition_timestamp_records_count,
        "missing_categories": list(org_ctx.missing_categories),
        "findings_using_organizer_evidence": rules_using_org_evidence,
        "timestamp_separation_summary": {
            "validator_uploaded_at": _iso(submission.uploaded_at),
            "portal_timestamps": [
                {
                    "record_id": r.id,
                    "evidence_id": r.evidence_id,
                    "official_portal_timestamp_raw": r.official_timestamp_raw,
                    "original_timezone": r.original_timezone,
                    "evidence_imported_at": _iso(r.imported_at),
                    "source_platform": r.source_platform,
                    "source_filename": r.source_filename,
                    "verification_status": r.verification_status,
                }
                for r in org_ctx.portal_timestamp_records
            ],
        },
        "evidence_items": [
            {
                "evidence_id": e.id,
                "category": e.evidence_category,
                "competition_id": e.competition_id,
                "submission_id": e.submission_id,
                "participant_id": e.participant_id,
                "original_filename": e.original_filename,
                "sha256": e.sha256,
                "source_type": e.source_type,
                "source_platform": e.source_platform,
                "source_timestamp_raw": e.source_timestamp_raw,
                "source_timezone": e.source_timezone,
                "imported_at": _iso(e.imported_at),
                "verification_status": e.verification_status,
                "evaluator_notes": e.evaluator_notes,
            }
            for e in org_ctx.evidence_items
        ],
    }

    return {
        "report_version": "7.0",
        "stage": "itch6_compliance_evaluation",
        "rulebook_title": comp.source.document_title,
        "generated_at": generated_at.isoformat(),
        "section_1_submission_overview": section_1_overview,
        "section_2_executive_summary": section_2_executive_summary,
        "section_3_deliverable_and_file_validation": section_3_files,
        "section_4_rule_by_rule_compliance": section_4_rules,
        "section_5_confirmed_violations": section_5_confirmed_violations,
        "section_6_potential_violations_and_warnings": section_6_potential_and_warnings,
        "section_7_manual_review_required": section_7_manual_review_checklist,
        "section_8_unverified_and_unsupported_requirements": {
            "unverified_or_ambiguous_rules": section_8_unverified,
            "unsupported_files": unsupported_files_notes,
        },
        "section_9_penalties": section_9_penalties,
        "section_10_methodology_and_disclaimer": section_10_methodology,
        "organizer_evidence_provenance": organizer_evidence_provenance,
    }


def _safe_text(value: Any, max_len: int | None = None) -> str:
    txt = str(value if value is not None else "—")
    if max_len and len(txt) > max_len:
        txt = txt[: max_len - 3] + "..."
    return escape(txt)


def _safe_link(url: str) -> str:
    clean = str(url).strip()
    if clean.lower().startswith(("http://", "https://")):
        href = escape(clean, {'"': "&quot;"})
        label = escape(clean)
        return f'<a href="{href}" color="#0369a1">{label}</a>'
    return escape(clean)


def render_compliance_report_pdf(report_data: dict[str, Any], output_path: Path) -> Path:
    """
    Generate a professionally formatted evaluator-facing PDF compliance report using ReportLab,
    covering all 10 mandatory sections with clean tables, status colours, and page footers.
    """
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import (
        Paragraph,
        SimpleDocTemplate,
        Spacer,
        Table,
        TableStyle,
    )

    output_path.parent.mkdir(parents=True, exist_ok=True)

    doc = SimpleDocTemplate(
        str(output_path),
        pagesize=A4,
        leftMargin=16 * mm,
        rightMargin=16 * mm,
        topMargin=18 * mm,
        bottomMargin=18 * mm,
        title="TSG Inter IIT Digital Arts Cup — Compliance Evaluation Report",
        author="TSG Inter IIT Submission Validator",
    )

    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "ReportTitle",
        parent=styles["Heading1"],
        fontSize=16,
        leading=20,
        textColor=colors.HexColor("#0f172a"),
        spaceAfter=4,
    )
    subtitle_style = ParagraphStyle(
        "ReportSubtitle",
        parent=styles["Normal"],
        fontSize=9,
        leading=12,
        textColor=colors.HexColor("#475569"),
        spaceAfter=10,
    )
    h2_style = ParagraphStyle(
        "SectionHeading",
        parent=styles["Heading2"],
        fontSize=11.5,
        leading=15,
        textColor=colors.HexColor("#0369a1"),
        spaceBefore=12,
        spaceAfter=5,
    )
    body_style = ParagraphStyle(
        "BodySmall",
        parent=styles["Normal"],
        fontSize=8.2,
        leading=11,
        textColor=colors.HexColor("#1e293b"),
        spaceAfter=4,
    )
    cell_style = ParagraphStyle(
        "TableCell",
        parent=styles["Normal"],
        fontSize=7.4,
        leading=9.6,
        textColor=colors.HexColor("#1e293b"),
    )
    cell_bold = ParagraphStyle(
        "TableCellBold",
        parent=cell_style,
        fontName="Helvetica-Bold",
    )
    disclaimer_style = ParagraphStyle(
        "DisclaimerBox",
        parent=styles["Normal"],
        fontSize=8.3,
        leading=11.5,
        textColor=colors.HexColor("#7c2d12"),
    )

    s1 = report_data["section_1_submission_overview"]
    s2 = report_data["section_2_executive_summary"]
    s3 = report_data["section_3_deliverable_and_file_validation"]
    s4 = report_data["section_4_rule_by_rule_compliance"]
    s5 = report_data["section_5_confirmed_violations"]
    s6 = report_data["section_6_potential_violations_and_warnings"]
    s7 = report_data["section_7_manual_review_required"]
    s8 = report_data["section_8_unverified_and_unsupported_requirements"]
    s9 = report_data["section_9_penalties"]
    s10 = report_data["section_10_methodology_and_disclaimer"]

    story: list[Any] = []

    # Header
    story.append(
        Paragraph("TSG Inter IIT Submission Validator — Final Compliance Report", title_style)
    )
    story.append(
        Paragraph(
            f"{_safe_text(report_data.get('rulebook_title'))} · "
            f"Submission {_safe_text(s1['submission_id'])} · "
            f"{_safe_text(s1['competition_name'])} ({_safe_text(s1['event_code'])})",
            subtitle_style,
        )
    )

    # Section 1 — Submission Overview
    story.append(Paragraph("Section 1 — Submission Overview", h2_style))
    proc = s1["processing_completion_status"]
    overview_rows = [
        [Paragraph("<b>Submission ID</b>", cell_style), Paragraph(_safe_text(s1["submission_id"]), cell_style),
         Paragraph("<b>Competition</b>", cell_style), Paragraph(f"{_safe_text(s1['competition_name'])} ({_safe_text(s1['competition_id'])})", cell_style)],
        [Paragraph("<b>IIT Code & Status</b>", cell_style), Paragraph(f"{_safe_text(s1['iit_code'])} ({_safe_text(s1['iit_code_status'])})", cell_style),
         Paragraph("<b>Event Code</b>", cell_style), Paragraph(_safe_text(s1["event_code"]), cell_style)],
        [Paragraph("<b>Submitted At</b>", cell_style), Paragraph(_safe_text(s1["submitted_at"]), cell_style),
         Paragraph("<b>Uploaded Files</b>", cell_style), Paragraph(str(s1["uploaded_files_count"]), cell_style)],
        [Paragraph("<b>Pipeline Stages</b>", cell_style),
         Paragraph(
             f"S1: {_safe_text(proc['stage1_status'])} | S2: {_safe_text(proc['stage2_status'])} | "
             f"S5: {_safe_text(proc['stage5_status'])} | Compliance: {_safe_text(proc['compliance_evaluation_status'])}",
             cell_style,
         ),
         Paragraph("<b>Report Generated</b>", cell_style), Paragraph(_safe_text(s1["report_generated_at"]), cell_style)],
    ]
    t_ov = Table(overview_rows, colWidths=[30 * mm, 60 * mm, 28 * mm, 60 * mm])
    t_ov.setStyle(
        TableStyle(
            [
                ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#cbd5e1")),
                ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#f1f5f9")),
                ("BACKGROUND", (2, 0), (2, -1), colors.HexColor("#f1f5f9")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    story.append(t_ov)

    # Section 2 — Executive Summary
    story.append(Paragraph("Section 2 — Executive Summary", h2_style))
    counts = s2["counts"]
    status_label = str(s2["overall_compliance_status"]).upper().replace("_", " ")
    story.append(
        Paragraph(
            f"<b>Overall Compliance Status:</b> {_safe_text(status_label)}<br/>"
            f"{_safe_text(s2['overall_status_reason'])}",
            body_style,
        )
    )
    kpi_rows = [
        [
            Paragraph("<b>Applicable</b>", cell_style),
            Paragraph("<b>Compliant</b>", cell_style),
            Paragraph("<b>Violations</b>", cell_style),
            Paragraph("<b>Potential</b>", cell_style),
            Paragraph("<b>Manual Review</b>", cell_style),
            Paragraph("<b>Not Verifiable</b>", cell_style),
            Paragraph("<b>Not Applicable</b>", cell_style),
        ],
        [
            Paragraph(str(counts["total_applicable_rules"]), cell_bold),
            Paragraph(str(counts["compliant_rules"]), cell_bold),
            Paragraph(str(counts["confirmed_violations"]), cell_bold),
            Paragraph(str(counts["potential_violations"]), cell_bold),
            Paragraph(str(counts["manual_review_findings"]), cell_bold),
            Paragraph(str(counts["not_verifiable_rules"]), cell_bold),
            Paragraph(str(counts["not_applicable_rules"]), cell_bold),
        ],
    ]
    t_kpi = Table(kpi_rows, colWidths=[25.4 * mm] * 7)
    t_kpi.setStyle(
        TableStyle(
            [
                ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#cbd5e1")),
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e2e8f0")),
                ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    story.append(t_kpi)
    story.append(Spacer(1, 4))
    for obs in s2.get("most_important_observations", [])[:6]:
        story.append(Paragraph(f"• {_safe_text(obs)}", body_style))

    # Section 3 — Deliverable and File Validation
    story.append(Paragraph("Section 3 — Deliverable and File Validation", h2_style))
    if s3:
        file_rows = [
            [
                Paragraph("<b>Original / Final File</b>", cell_style),
                Paragraph("<b>Type</b>", cell_style),
                Paragraph("<b>Stage 1</b>", cell_style),
                Paragraph("<b>Stage 2 Naming</b>", cell_style),
                Paragraph("<b>Stage 5 AI</b>", cell_style),
                Paragraph("<b>Related Rules</b>", cell_style),
            ]
        ]
        for fitem in s3:
            s5_res = fitem["stage5_assessment_result"]
            s5_txt = s5_res.get("assessment_status", "not_available")
            if s5_res.get("overall_score") is not None:
                s5_txt += f" ({s5_res['overall_score']:.1f}%{' RED FLAG' if s5_res.get('red_flag') else ''})"
            rel_rules = ", ".join(r["rule_id"].split(".")[-1] for r in fitem["related_compliance_findings"][:4]) or "—"
            file_rows.append(
                [
                    Paragraph(
                        f"{_safe_text(fitem['original_filename'], 45)}<br/>"
                        f"<font color='#475569'>→ {_safe_text(fitem['final_processed_filename'], 45)}</font>",
                        cell_style,
                    ),
                    Paragraph(_safe_text(fitem["file_type"]), cell_style),
                    Paragraph(_safe_text(fitem["stage1_result"]["processing_status"]), cell_style),
                    Paragraph(_safe_text(fitem["stage2_naming_result"]["status"]), cell_style),
                    Paragraph(_safe_text(s5_txt), cell_style),
                    Paragraph(_safe_text(rel_rules, 60), cell_style),
                ]
            )
        t_files = Table(file_rows, colWidths=[46 * mm, 16 * mm, 30 * mm, 24 * mm, 32 * mm, 30 * mm], repeatRows=1)
        t_files.setStyle(
            TableStyle(
                [
                    ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#cbd5e1")),
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e2e8f0")),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("TOPPADDING", (0, 0), (-1, -1), 3),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                ]
            )
        )
        story.append(t_files)
        files_with_sources = [
            fitem
            for fitem in s3
            if (fitem.get("stage2_image_sources") or {}).get("source_page_urls")
        ]
        files_with_no_matches = [
            fitem
            for fitem in s3
            if (fitem.get("stage2_image_sources") or {}).get("no_matches_found")
        ]
        if files_with_sources:
            story.append(Spacer(1, 4))
            story.append(
                Paragraph(
                    "<b>Reverse-Image Matched Source Links (Primary Source Matches — Evidence for Human Review):</b>",
                    body_style,
                )
            )
            for fitem in files_with_sources:
                img_src = fitem["stage2_image_sources"]
                matches = img_src.get("primary_source_matches") or []
                if matches:
                    rendered_lines: list[str] = []
                    for m in matches:
                        if not m.get("source_page_url"):
                            continue
                        title_str = (
                            f"<b>{_safe_text(m['page_title'], 120)}</b> — "
                            if m.get("page_title")
                            else ""
                        )
                        sim_suffix = (
                            f" (similarity {m['similarity_score']:.2f})"
                            if isinstance(m.get("similarity_score"), (int, float))
                            else ""
                        )
                        match_imgs = [
                            u
                            for u in (m.get("matching_image_urls") or [])
                            if isinstance(u, str) and u
                        ]
                        if not match_imgs and m.get("matched_image_url"):
                            match_imgs = [m["matched_image_url"]]
                        imgs_suffix = (
                            "<br/>&nbsp;&nbsp;&nbsp;&nbsp;Matching image(s): "
                            + ", ".join(_safe_link(u) for u in match_imgs)
                            if match_imgs
                            else ""
                        )
                        rendered_lines.append(
                            f"&nbsp;&nbsp;• [{_safe_text(m.get('image_location') or 'image')}] "
                            f"{title_str}{_safe_link(m['source_page_url'])}{sim_suffix}{imgs_suffix}"
                        )
                    links_html = "<br/>".join(rendered_lines)
                else:
                    links_html = "<br/>".join(
                        f"&nbsp;&nbsp;• {_safe_link(url)}"
                        for url in img_src.get("source_page_urls", [])
                    )
                story.append(
                    Paragraph(
                        f"<b>{_safe_text(fitem['final_processed_filename'])}</b>:<br/>{links_html}",
                        body_style,
                    )
                )
        elif files_with_no_matches:
            story.append(Spacer(1, 4))
            story.append(
                Paragraph(
                    "<b>Reverse-Image Source Discovery:</b> No matches found for analysed submission image(s).",
                    body_style,
                )
            )
    else:
        story.append(Paragraph("No uploaded files recorded for this submission.", body_style))

    # Section 4 — Rule-by-Rule Compliance
    story.append(Paragraph("Section 4 — Rule-by-Rule Compliance", h2_style))
    rule_rows = [
        [
            Paragraph("<b>Rule ID / Page</b>", cell_style),
            Paragraph("<b>Wording &amp; Interpretation</b>", cell_style),
            Paragraph("<b>Status</b>", cell_style),
            Paragraph("<b>Explanation &amp; Evidence</b>", cell_style),
            Paragraph("<b>Review / Penalty</b>", cell_style),
        ]
    ]
    for r in s4:
        ev_summary = "; ".join(e["evidence_description"] for e in r["evidence"][:2])
        rule_source_urls = list(
            dict.fromkeys(
                e["technical_details"]["source_page_url"]
                for e in r["evidence"]
                if e.get("evidence_type")
                in ("reverse_image_high_confidence_match", "reverse_image_source_match")
                and isinstance(e.get("technical_details"), dict)
                and e["technical_details"].get("source_page_url")
            )
        )
        source_links_suffix = (
            "<br/><font color='#0369a1'>Sources: "
            + ", ".join(_safe_link(url) for url in rule_source_urls)
            + "</font>"
            if rule_source_urls
            else ""
        )
        pen_txt = (
            f"Penalty p.{r['penalty']['penalty_page']}: {r['penalty']['penalty_name']}"
            if r["penalty"]
            else "None specified"
        )
        rev_txt = f"Review: {'YES' if r['requires_human_review'] else 'No'} ({r['human_review']['latest_decision']})"
        rule_rows.append(
            [
                Paragraph(
                    f"<b>{_safe_text(r['rule_id'])}</b><br/>p.{r['rulebook_page']} · {_safe_text(r['rule_category'])}",
                    cell_style,
                ),
                Paragraph(
                    f"<i>\"{_safe_text(r['original_wording'], 180)}\"</i><br/>{_safe_text(r['interpretation'], 160)}",
                    cell_style,
                ),
                Paragraph(f"<b>{_safe_text(r['compliance_status'].upper())}</b>", cell_style),
                Paragraph(
                    f"{_safe_text(r['explanation'], 240)}<br/>"
                    f"<font color='#475569'>Evidence: {_safe_text(ev_summary, 180)}</font>"
                    f"{source_links_suffix}",
                    cell_style,
                ),
                Paragraph(f"{_safe_text(rev_txt)}<br/>{_safe_text(pen_txt, 90)}", cell_style),
            ]
        )
    t_rules = Table(rule_rows, colWidths=[31 * mm, 46 * mm, 22 * mm, 53 * mm, 26 * mm], repeatRows=1)
    t_rules.setStyle(
        TableStyle(
            [
                ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#cbd5e1")),
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e2e8f0")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("TOPPADDING", (0, 0), (-1, -1), 3),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
            ]
        )
    )
    story.append(t_rules)

    # Section 5 — Confirmed Violations
    story.append(Paragraph("Section 5 — Confirmed Violations", h2_style))
    if not s5:
        story.append(Paragraph("No confirmed rule violations were established by automated checks.", body_style))
    else:
        for v in s5:
            pen = v["specified_penalty"]["penalty_wording"] if v["specified_penalty"] else "No specific numerical penalty stated."
            story.append(
                Paragraph(
                    f"<b>{_safe_text(v['rule_id'])} (p.{v['rulebook_page']}): {_safe_text(v['rule_title'])}</b><br/>"
                    f"Violation: {_safe_text(v['what_was_violated'])}<br/>"
                    f"Rulebook wording: <i>\"{_safe_text(v['original_wording'])}\"</i><br/>"
                    f"Affected files: {_safe_text(', '.join(v['affected_files']) or 'Submission package')}<br/>"
                    f"Rulebook penalty: {_safe_text(pen)}",
                    body_style,
                )
            )

    # Section 6 — Potential Violations and Warnings
    story.append(Paragraph("Section 6 — Potential Violations and Warnings", h2_style))
    if not s6:
        story.append(Paragraph("No potential violations or AI/asset warnings were raised.", body_style))
    else:
        for pv in s6:
            pv_urls = pv.get("matched_source_urls") or []
            pv_links_html = (
                "<br/>Matched source URLs: " + ", ".join(_safe_link(u) for u in pv_urls)
                if pv_urls
                else ""
            )
            story.append(
                Paragraph(
                    f"<b>{_safe_text(pv['rule_id'])} (p.{pv['rulebook_page']}): {_safe_text(pv['rule_title'])}</b> "
                    "[POTENTIAL — NOT CONFIRMED]<br/>"
                    f"{_safe_text(pv['explanation'])}<br/>"
                    f"Affected files: {_safe_text(', '.join(pv['affected_files']) or 'See evidence')}"
                    f"{pv_links_html}",
                    body_style,
                )
            )

    # Section 7 — Manual Review Required
    story.append(Paragraph("Section 7 — Manual Review Required (Evaluator Checklist)", h2_style))
    if not s7:
        story.append(Paragraph("No rules are flagged for manual review.", body_style))
    else:
        for idx, item in enumerate(s7, start=1):
            rev_urls = item.get("matched_source_urls") or []
            rev_links_html = (
                "<br/>&nbsp;&nbsp;Matched source URL(s): "
                + ", ".join(_safe_link(u) for u in rev_urls)
                if rev_urls
                else ""
            )
            story.append(
                Paragraph(
                    f"{idx}. <b>{_safe_text(item['rule_id'])}</b> (p.{item['rulebook_page']}, "
                    f"automated={_safe_text(item['automated_status'])}, decision={_safe_text(item['latest_human_decision'])}): "
                    f"{_safe_text(item['what_to_inspect'])} "
                    f"<font color='#475569'>[Why: {_safe_text(item['why_automation_could_not_decide'], 160)}]</font>"
                    f"{rev_links_html}",
                    body_style,
                )
            )

    # Section 8 — Unverified and Unsupported Requirements
    story.append(Paragraph("Section 8 — Unverified and Unsupported Requirements", h2_style))
    unv_rules = s8.get("unverified_or_ambiguous_rules", [])
    unsup_files = s8.get("unsupported_files", [])
    if not unv_rules and not unsup_files:
        story.append(Paragraph("All applicable requirements were automatically verifiable.", body_style))
    else:
        for u in unv_rules:
            story.append(
                Paragraph(
                    f"• <b>{_safe_text(u['rule_id'])} (p.{u['rulebook_page']}, {_safe_text(u['compliance_status'])})</b>: "
                    f"{_safe_text(u['reason'], 240)}",
                    body_style,
                )
            )
        for uf in unsup_files:
            story.append(
                Paragraph(
                    f"• Unsupported/not-assessable file <b>{_safe_text(uf['filename'])}</b> ({_safe_text(uf['format'])}): "
                    f"{_safe_text(uf['reason'])}",
                    body_style,
                )
            )

    # Section 9 — Penalties
    story.append(Paragraph("Section 9 — Rulebook Penalties (Reference Only Unless Confirmed)", h2_style))
    if not s9:
        story.append(Paragraph("No rulebook penalties linked to evaluated findings.", body_style))
    else:
        for p in s9:
            det = p.get("details") or {}
            calc_note = det.get("calculation_note") or ""
            matched = det.get("matched_tier")
            matched_str = (
                f" | Matched tier: {matched['tier_label']} ({matched.get('points_deducted')} pts, {matched.get('action')})"
                if matched
                else ""
            )
            story.append(
                Paragraph(
                    f"• <b>{_safe_text(p['penalty_name'])}</b> (Rule {_safe_text(p['rule_id'])}, p.{p['penalty_page']}, "
                    f"finding={_safe_text(p['finding_status'])}){_safe_text(matched_str)}<br/>"
                    f"Exact rulebook wording: <i>\"{_safe_text(p['penalty_wording'])}\"</i><br/>"
                    f"<font color='#475569'>{_safe_text(calc_note)}</font>",
                    body_style,
                )
            )

    # Organizer-Provided Evidence Provenance (Itch 7)
    org_prov = report_data.get("organizer_evidence_provenance") or {}
    org_items = org_prov.get("evidence_items") or []
    org_findings = org_prov.get("findings_using_organizer_evidence") or []
    story.append(Paragraph("Organizer-Provided Evidence & Provenance (Itch 7)", h2_style))
    if not org_items:
        story.append(
            Paragraph(
                "No organizer-provided external evidence was linked to this submission at evaluation time. "
                "Missing organizer evidence is never treated as a confirmed rule violation.",
                body_style,
            )
        )
    else:
        story.append(
            Paragraph(
                f"<b>Linked Evidence Items:</b> {org_prov.get('total_linked_evidence', 0)} "
                f"(Verified: {org_prov.get('verified_evidence_count', 0)}) · "
                f"<b>Findings Using Organizer Evidence:</b> {len(org_findings)}",
                body_style,
            )
        )
        ev_rows = [
            [
                Paragraph("<b>Evidence ID</b>", cell_style),
                Paragraph("<b>Category</b>", cell_style),
                Paragraph("<b>Filename &amp; Source</b>", cell_style),
                Paragraph("<b>Status</b>", cell_style),
                Paragraph("<b>SHA-256 (Prefix)</b>", cell_style),
            ]
        ]
        for item in org_items[:25]:
            ev_rows.append(
                [
                    Paragraph(_safe_text(item.get("evidence_id")), cell_style),
                    Paragraph(_safe_text(item.get("category")), cell_style),
                    Paragraph(
                        f"{_safe_text(item.get('original_filename'), 40)}<br/>"
                        f"<font color='#475569'>{_safe_text(item.get('source_platform') or item.get('source_type'))}</font>",
                        cell_style,
                    ),
                    Paragraph(_safe_text(item.get("verification_status")).upper(), cell_style),
                    Paragraph(_safe_text(str(item.get("sha256") or "")[:16]), cell_style),
                ]
            )
        ev_tbl = Table(
            ev_rows,
            colWidths=[35 * mm, 41 * mm, 48 * mm, 24 * mm, 30 * mm],
            repeatRows=1,
        )
        ev_tbl.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e2e8f0")),
                    ("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#cbd5e1")),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("LEFTPADDING", (0, 0), (-1, -1), 4),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                    ("TOPPADDING", (0, 0), (-1, -1), 3),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                ]
            )
        )
        story.append(ev_tbl)
        story.append(Spacer(1, 4))
        if org_findings:
            story.append(
                Paragraph(
                    "<b>Compliance Findings Influenced by Organizer Evidence:</b> "
                    + ", ".join(
                        f"{_safe_text(f['rule_id'])} ({_safe_text(f['compliance_status'])})"
                        for f in org_findings
                    ),
                    body_style,
                )
            )
        story.append(Spacer(1, 4))

    # Section 10 — Methodology and Disclaimer
    story.append(Paragraph("Section 10 — Methodology and Disclaimer", h2_style))
    stages_str = ", ".join(
        f"{st['stage']} ({'available' if st['available'] else 'unavailable'})"
        for st in s10["automated_stages_used"]
    )
    story.append(Paragraph(f"<b>Automated Stages Used:</b> {_safe_text(stages_str)}", body_style))
    story.append(Paragraph("<b>AI Assessment &amp; Reverse-Image Limitations:</b>", body_style))
    for lim in s10["ai_assessment_limitations"] + s10["reverse_image_search_limitations"]:
        story.append(Paragraph(f"• {_safe_text(lim)}", body_style))
    story.append(Spacer(1, 5))

    disc_table = Table([[Paragraph(f"<b>IMPORTANT DISCLAIMER:</b> {_safe_text(s10['mandatory_disclaimer'])}", disclaimer_style)]], colWidths=[178 * mm])
    disc_table.setStyle(
        TableStyle(
            [
                ("BOX", (0, 0), (-1, -1), 0.8, colors.HexColor("#ea580c")),
                ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#fff7ed")),
                ("LEFTPADDING", (0, 0), (-1, -1), 8),
                ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                ("TOPPADDING", (0, 0), (-1, -1), 6),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
            ]
        )
    )
    story.append(disc_table)

    def _add_page_footer(canvas: Any, doc_obj: Any) -> None:
        canvas.saveState()
        canvas.setFont("Helvetica", 7.5)
        canvas.setFillColor(colors.HexColor("#64748b"))
        canvas.drawString(
            16 * mm,
            10 * mm,
            f"TSG Inter IIT Submission Validator · {s1['submission_id']} · Automated Compliance Report (Human Review Required)",
        )
        canvas.drawRightString(A4[0] - 16 * mm, 10 * mm, f"Page {doc_obj.page}")
        canvas.restoreState()

    doc.build(story, onFirstPage=_add_page_footer, onLaterPages=_add_page_footer)
    return output_path


__all__ = [
    "COMPLIANCE_JSON_REPORT_FILENAME",
    "COMPLIANCE_PDF_REPORT_FILENAME",
    "build_compliance_report_json",
    "render_compliance_report_pdf",
]
