from datetime import datetime, timezone
import json
import logging

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.storage import StorageManager
from app.models.compliance import (
    ComplianceEvaluationRun,
    ComplianceEvidence,
    ComplianceRunStatus,
    HumanReview,
    HumanReviewDecision,
    OverallComplianceStatus,
    RuleEvaluation,
)
from app.models.submission import ProcessingEvent, Submission, SubmissionStatus
from app.processing.compliance.base import (
    COMPLIANCE_JSON_REPORT_FILENAME,
    COMPLIANCE_PDF_REPORT_FILENAME,
)
from app.processing.compliance.evidence_mapper import build_evaluation_context
from app.processing.compliance.registry import ComplianceRuleRegistry
from app.processing.compliance.report_generator import (
    build_compliance_report_json,
    render_compliance_report_pdf,
)
from app.processing.compliance.status import determine_overall_status
from app.rules.registry import RulesRegistry, get_rules_registry

logger = logging.getLogger(__name__)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class ComplianceEvaluator:
    """
    End-to-end Itch 6 Rule-Based Compliance Evaluation & Report Orchestrator.

    Guarantees:
    - Uses the centralized Itch 2 RulesRegistry as the single source of truth.
    - Consumes Stage 1, Stage 2, and Stage 5 outputs without modifying any originals or
      earlier stage manifests.
    - Gracefully handles partial Stage 2 or Stage 5 failures by evaluating rules supported
      by available evidence and explicitly marking missing evidence without skipping rules.
    - Creates append-only ComplianceEvaluationRun records (`run_number` incremented on rerun).
    - Generates both `compliance_report.json` and professionally formatted `compliance_report.pdf`.
    """

    def __init__(
        self,
        *,
        storage: StorageManager,
        rules_registry: RulesRegistry | None = None,
        settings: Settings | None = None,
    ) -> None:
        self.storage = storage
        self.rules_registry = rules_registry or get_rules_registry()
        self.settings = settings or get_settings()
        self.rule_registry = ComplianceRuleRegistry()

    def evaluate_submission(
        self,
        db: Session,
        submission_id: str,
        *,
        job_id: str | None = None,
    ) -> ComplianceEvaluationRun:
        submission = db.get(Submission, submission_id)
        if submission is None:
            raise ValueError(f"Submission '{submission_id}' not found in database.")

        if submission.status not in (
            SubmissionStatus.COMPLETED.value,
            SubmissionStatus.COMPLETED_WITH_WARNINGS.value,
        ):
            raise ValueError(
                f"Compliance evaluation requires Stage 1 to complete first; "
                f"current Stage 1 status is '{submission.status}'."
            )

        competition = self.rules_registry.get_competition(submission.competition_id)
        dirs = self.storage.ensure_submission_directories(submission.id)
        reports_dir = dirs["reports"]

        prev_run = db.scalars(
            select(ComplianceEvaluationRun)
            .where(ComplianceEvaluationRun.submission_id == submission.id)
            .order_by(ComplianceEvaluationRun.run_number.desc())
            .limit(1)
        ).first()
        next_run_number = (prev_run.run_number + 1) if prev_run else 1

        context = build_evaluation_context(
            db,
            submission,
            competition,
            storage=self.storage,
            settings=self.settings,
        )

        run = ComplianceEvaluationRun(
            submission_id=submission.id,
            competition_id=competition.competition_id,
            stage2_run_id=context.stage2_run.id if context.stage2_run else None,
            stage5_run_id=context.stage5_run.id if context.stage5_run else None,
            run_number=next_run_number,
            evaluation_status=ComplianceRunStatus.EVALUATING.value,
            current_operation="Evaluating competition rules against Stage 1, 2 & 5 evidence",
            job_id=job_id,
            overall_status=OverallComplianceStatus.EVALUATION_INCOMPLETE.value,
            overall_status_reason="Evaluation in progress.",
            total_rules_in_competition=len(competition.rules),
            stage1_available=context.stage1_available,
            stage2_available=context.stage2_available,
            stage5_available=context.stage5_available,
            partial_evidence_warning=(
                " ".join(context.partial_warnings) if context.partial_warnings else None
            ),
            started_at=_utc_now(),
        )
        db.add(run)
        db.flush()

        submission.current_stage = "compliance"
        submission.current_operation = "Running Itch 6 rule-based compliance evaluation"
        db.add(
            ProcessingEvent(
                submission_id=submission.id,
                stage="compliance",
                event_type="compliance_evaluation_started",
                level="info",
                message=(
                    f"Started compliance evaluation run #{next_run_number} for "
                    f"'{competition.display_name}' ({len(competition.rules)} rules)."
                ),
                details_json={
                    "compliance_run_id": run.id,
                    "run_number": next_run_number,
                    "stage1_available": context.stage1_available,
                    "stage2_available": context.stage2_available,
                    "stage5_available": context.stage5_available,
                },
            )
        )
        db.commit()

        try:
            drafts = self.rule_registry.evaluate_all(context)

            has_observations = bool(
                context.iit_assignment.is_temporary
                or context.partial_warnings
                or any(f.was_converted for f in context.files)
            )
            status_result = determine_overall_status(
                drafts,
                stage1_available=context.stage1_available,
                has_non_critical_observations=has_observations,
                evaluation_failed=False,
            )

            persisted_rule_evals: list[RuleEvaluation] = []
            evidence_by_rule_eval_id: dict[str, list[ComplianceEvidence]] = {}
            reviews_by_rule_eval_id: dict[str, list[HumanReview]] = {}

            for draft in drafts:
                pen = draft.penalty
                reval = RuleEvaluation(
                    evaluation_run_id=run.id,
                    submission_id=submission.id,
                    competition_id=draft.competition_id,
                    rule_id=draft.rule_id,
                    rule_title=draft.rule_title,
                    rule_category=draft.rule_category,
                    rule_policy_status=draft.rule_policy_status,
                    rulebook_page=draft.rulebook_page,
                    rule_number=draft.rule_number,
                    original_wording=draft.original_wording,
                    interpretation=draft.interpretation,
                    applicability=draft.applicability.value,
                    applicability_reason=draft.applicability_reason,
                    compliance_status=draft.compliance_status.value,
                    severity=draft.severity.value,
                    explanation=draft.explanation,
                    requires_human_review=draft.requires_human_review,
                    manual_review_action=draft.manual_review_action,
                    is_ambiguous=draft.is_ambiguous,
                    ambiguity_notes=draft.ambiguity_notes,
                    conflicting_rule_ids_json=draft.conflicting_rule_ids,
                    related_file_ids_json=draft.related_file_ids,
                    related_stages_json=draft.related_stages,
                    penalty_id=pen.penalty_id if pen else None,
                    penalty_name=pen.penalty_name if pen else None,
                    penalty_wording=pen.penalty_wording if pen else None,
                    penalty_page=pen.penalty_page if pen else None,
                    penalty_condition=pen.penalty_condition if pen else None,
                    penalty_details_json=pen.penalty_details if pen else {},
                    latest_review_decision=HumanReviewDecision.PENDING_REVIEW.value,
                    evaluated_at=draft.evaluated_at,
                )
                db.add(reval)
                db.flush()

                ev_rows: list[ComplianceEvidence] = []
                for ev_draft in draft.evidence_items:
                    ev_row = ComplianceEvidence(
                        rule_evaluation_id=reval.id,
                        evaluation_run_id=run.id,
                        submission_id=submission.id,
                        source_stage=ev_draft.source_stage,
                        source_file_id=ev_draft.source_file_id,
                        source_filename=ev_draft.source_filename,
                        evidence_type=ev_draft.evidence_type,
                        evidence_description=ev_draft.evidence_description,
                        technical_details_json=ev_draft.technical_details,
                        document_page=ev_draft.document_page,
                        video_timestamp_seconds=ev_draft.video_timestamp_seconds,
                        rulebook_page=ev_draft.rulebook_page,
                    )
                    db.add(ev_row)
                    ev_rows.append(ev_row)

                persisted_rule_evals.append(reval)
                evidence_by_rule_eval_id[reval.id] = ev_rows
                reviews_by_rule_eval_id[reval.id] = []

            counts = status_result.counts
            run.overall_status = status_result.overall_status.value
            run.overall_status_reason = status_result.reason
            run.total_rules_in_competition = counts.total_rules_in_competition
            run.total_applicable_rules = counts.total_applicable_rules
            run.compliant_rules = counts.compliant_rules
            run.confirmed_violations = counts.confirmed_violations
            run.potential_violations = counts.potential_violations
            run.manual_review_findings = counts.manual_review_findings
            run.not_verifiable_rules = counts.not_verifiable_rules
            run.not_applicable_rules = counts.not_applicable_rules
            run.rules_requiring_human_review = counts.rules_requiring_human_review
            org_items = context.organizer_evidence.evidence_items
            org_verified_ids = [
                e.id for e in org_items if e.verification_status == "verified"
            ]
            rules_using_org = sorted(
                {
                    d.rule_id
                    for d in drafts
                    if any(ev.source_stage == "organizer_evidence" for ev in d.evidence_items)
                }
            )
            run.metadata_json = {
                "iit_code": context.iit_assignment.iit_code,
                "iit_code_status": "TEMPORARY" if context.iit_assignment.is_temporary else "CONFIRMED",
                "iit_code_note": context.iit_assignment.note,
                "event_code": context.event_code,
                "partial_warnings": context.partial_warnings,
                "scoring_methodology": {
                    "deterministic_verified_denominator": counts.deterministic_verified_denominator,
                    "deterministic_compliance_ratio": counts.deterministic_compliance_ratio,
                    "verification_coverage_ratio": counts.verification_coverage_ratio,
                    "note": counts.methodology_note,
                },
                "organizer_evidence_summary": {
                    "total_linked_evidence": len(org_items),
                    "verified_evidence_count": len(org_verified_ids),
                    "linked_evidence_ids": [e.id for e in org_items],
                    "verified_evidence_ids": org_verified_ids,
                    "linked_timestamp_records_count": len(context.organizer_evidence.timestamp_records),
                    "unmatched_competition_evidence_count": context.organizer_evidence.unmatched_competition_evidence_count,
                    "unmatched_competition_timestamp_records_count": context.organizer_evidence.unmatched_competition_timestamp_records_count,
                    "missing_categories": list(context.organizer_evidence.missing_categories),
                    "rules_using_organizer_evidence": rules_using_org,
                },
            }

            run.evaluation_status = (
                ComplianceRunStatus.COMPLETED_WITH_WARNINGS.value
                if context.partial_warnings
                else ComplianceRunStatus.COMPLETED.value
            )
            run.current_operation = "Generating final compliance JSON & PDF reports"
            db.flush()

            report_json_data = build_compliance_report_json(
                context=context,
                run=run,
                rule_evaluations=persisted_rule_evals,
                evidence_by_rule_eval_id=evidence_by_rule_eval_id,
                reviews_by_rule_eval_id=reviews_by_rule_eval_id,
            )

            json_disk_path = reports_dir / COMPLIANCE_JSON_REPORT_FILENAME
            json_disk_path.write_text(
                json.dumps(report_json_data, indent=2, default=str),
                encoding="utf-8",
            )
            run.json_report_path = json_disk_path.relative_to(self.storage.root).as_posix()

            pdf_warning: str | None = None
            pdf_disk_path = reports_dir / COMPLIANCE_PDF_REPORT_FILENAME
            try:
                render_compliance_report_pdf(report_json_data, pdf_disk_path)
                run.pdf_report_path = pdf_disk_path.relative_to(self.storage.root).as_posix()
            except Exception as pdf_exc:
                logger.exception(
                    "Failed to render PDF compliance report; JSON audit report still preserved",
                    extra={"submission_id": submission.id},
                )
                pdf_warning = f"PDF report generation failed: {pdf_exc.__class__.__name__}: {pdf_exc}"
                run.partial_evidence_warning = (
                    f"{run.partial_evidence_warning} | {pdf_warning}"
                    if run.partial_evidence_warning
                    else pdf_warning
                )
                run.evaluation_status = ComplianceRunStatus.COMPLETED_WITH_WARNINGS.value
                report_json_data["section_1_submission_overview"]["processing_completion_status"][
                    "compliance_evaluation_status"
                ] = run.evaluation_status
                report_json_data["section_2_executive_summary"][
                    "most_important_observations"
                ].append(pdf_warning)
                json_disk_path.write_text(
                    json.dumps(report_json_data, indent=2, default=str),
                    encoding="utf-8",
                )

            run.current_operation = "Compliance evaluation and report generation completed"
            run.completed_at = _utc_now()
            submission.current_operation = "Compliance evaluation completed"

            db.add(
                ProcessingEvent(
                    submission_id=submission.id,
                    stage="compliance",
                    event_type="compliance_evaluation_completed",
                    level="warning" if (context.partial_warnings or pdf_warning) else "info",
                    message=(
                        f"Completed compliance evaluation run #{next_run_number}: "
                        f"overall_status='{run.overall_status}' "
                        f"(compliant={run.compliant_rules}, violations={run.confirmed_violations}, "
                        f"potential={run.potential_violations}, manual_review={run.manual_review_findings}, "
                        f"not_verifiable={run.not_verifiable_rules})."
                    ),
                    details_json={
                        "compliance_run_id": run.id,
                        "overall_status": run.overall_status,
                        "pdf_generated": bool(run.pdf_report_path),
                        "json_generated": bool(run.json_report_path),
                    },
                )
            )
            db.commit()
            db.refresh(run)
            return run
        except Exception as exc:
            logger.exception(
                "Compliance evaluation failed",
                extra={"submission_id": submission.id, "compliance_run_id": run.id},
            )
            run.evaluation_status = ComplianceRunStatus.FAILED.value
            run.overall_status = OverallComplianceStatus.EVALUATION_INCOMPLETE.value
            run.overall_status_reason = f"Evaluation failed: {exc.__class__.__name__}: {exc}"
            run.error_message = f"{exc.__class__.__name__}: {exc}"
            run.current_operation = "Compliance evaluation failed"
            run.completed_at = _utc_now()
            db.add(
                ProcessingEvent(
                    submission_id=submission.id,
                    stage="compliance",
                    event_type="compliance_evaluation_failed",
                    level="error",
                    message=f"Compliance evaluation failed: {exc.__class__.__name__}: {exc}",
                )
            )
            db.commit()
            db.refresh(run)
            return run
