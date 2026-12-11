from datetime import datetime, timezone
import json
import logging

from fastapi import APIRouter, Depends, Query, status
from fastapi.responses import FileResponse, JSONResponse
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.exceptions import (
    ComplianceNotFoundError,
    ComplianceNotReadyError,
    ComplianceReportNotFoundError,
    RuleEvaluationNotFoundError,
    SubmissionNotFoundError,
    SubmissionValidationError,
)
from app.core.storage import StorageManager, get_storage_manager
from app.database.session import get_db
from app.models.compliance import (
    ComplianceEvaluationRun,
    ComplianceEvidence,
    ComplianceRunStatus,
    HumanReview,
    OverallComplianceStatus,
    RuleEvaluation,
)
from app.models.stage5 import Stage5Run, Stage5RunStatus
from app.models.submission import ProcessingEvent, Submission, SubmissionStatus
from app.processing.compliance.base import (
    COMPLIANCE_JSON_REPORT_FILENAME,
    COMPLIANCE_PDF_REPORT_FILENAME,
    MANDATORY_REPORT_DISCLAIMER,
)
from app.processing.compliance.evaluator import ComplianceEvaluator
from app.processing.compliance.evidence_mapper import build_evaluation_context
from app.processing.evidence.service import log_compliance_rerun_for_submission_evidence
from app.processing.compliance.report_generator import (
    build_compliance_report_json,
    render_compliance_report_pdf,
)
from app.processing.compliance.review_service import (
    get_latest_compliance_run,
    list_human_reviews,
    record_human_review,
)
from app.rules.registry import get_rules_registry
from app.schemas.compliance import (
    ComplianceCountsSchema,
    ComplianceEvidenceSchema,
    ComplianceHealthResponse,
    ComplianceProgressResponse,
    ComplianceRunSchema,
    ComplianceRulesListResponse,
    ComplianceSummaryResponse,
    ComplianceTriggerResponse,
    HumanReviewCreateRequest,
    HumanReviewCreateResponse,
    HumanReviewSchema,
    HumanReviewsListResponse,
    PenaltySummarySchema,
    RuleEvaluationDetailResponse,
    RuleEvaluationSummarySchema,
)
from app.schemas.submission import ProcessingEventSchema
from app.workers.tasks import enqueue_compliance_evaluation_job

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Itch 6 Compliance Evaluation"])


def _get_submission_or_404(db: Session, submission_id: str) -> Submission:
    submission = db.get(Submission, submission_id)
    if submission is None:
        raise SubmissionNotFoundError(submission_id)
    return submission


def _get_latest_stage5_run(db: Session, submission_id: str) -> Stage5Run | None:
    return db.scalars(
        select(Stage5Run)
        .where(Stage5Run.submission_id == submission_id)
        .order_by(Stage5Run.run_number.desc())
        .limit(1)
    ).first()


def _get_latest_compliance_run_or_404(
    db: Session, submission_id: str
) -> ComplianceEvaluationRun:
    run = get_latest_compliance_run(db, submission_id)
    if run is None:
        raise ComplianceNotFoundError(submission_id)
    return run


def _to_run_schema(run: ComplianceEvaluationRun) -> ComplianceRunSchema:
    meta = run.metadata_json or {}
    return ComplianceRunSchema(
        id=run.id,
        submission_id=run.submission_id,
        competition_id=run.competition_id,
        stage2_run_id=run.stage2_run_id,
        stage5_run_id=run.stage5_run_id,
        run_number=run.run_number,
        evaluation_status=run.evaluation_status,
        current_operation=run.current_operation,
        job_id=run.job_id,
        overall_status=run.overall_status,
        overall_status_reason=run.overall_status_reason,
        stage1_available=run.stage1_available,
        stage2_available=run.stage2_available,
        stage5_available=run.stage5_available,
        partial_evidence_warning=run.partial_evidence_warning,
        json_report_available=bool(run.json_report_path),
        pdf_report_available=bool(run.pdf_report_path),
        iit_code=meta.get("iit_code"),
        iit_code_status=meta.get("iit_code_status"),
        event_code=meta.get("event_code"),
        organizer_evidence_summary=meta.get("organizer_evidence_summary") or {},
        error_message=run.error_message,
        started_at=run.started_at,
        completed_at=run.completed_at,
        created_at=run.created_at,
        updated_at=run.updated_at,
    )


def _to_evidence_schema(ev: ComplianceEvidence) -> ComplianceEvidenceSchema:
    return ComplianceEvidenceSchema(
        id=ev.id,
        rule_evaluation_id=ev.rule_evaluation_id,
        source_stage=ev.source_stage,
        source_file_id=ev.source_file_id,
        source_filename=ev.source_filename,
        evidence_type=ev.evidence_type,
        evidence_description=ev.evidence_description,
        technical_details=ev.technical_details_json or {},
        document_page=ev.document_page,
        video_timestamp_seconds=ev.video_timestamp_seconds,
        rulebook_page=ev.rulebook_page,
        created_at=ev.created_at,
    )


def _to_review_schema(rev: HumanReview) -> HumanReviewSchema:
    return HumanReviewSchema(
        id=rev.id,
        rule_evaluation_id=rev.rule_evaluation_id,
        evaluation_run_id=rev.evaluation_run_id,
        submission_id=rev.submission_id,
        rule_id=rev.rule_id,
        reviewer_decision=rev.reviewer_decision,
        previous_decision=rev.previous_decision,
        reviewer_note=rev.reviewer_note,
        related_evidence_ids=list(rev.related_evidence_ids_json or []),
        automated_status_snapshot=rev.automated_status_snapshot,
        reviewed_at=rev.reviewed_at,
        created_at=rev.created_at,
    )


def _to_rule_eval_schema(
    row: RuleEvaluation,
    *,
    evidence_count: int = 0,
    review_count: int = 0,
) -> RuleEvaluationSummarySchema:
    penalty = (
        PenaltySummarySchema(
            penalty_id=row.penalty_id,
            penalty_name=row.penalty_name or row.penalty_id,
            penalty_wording=row.penalty_wording or "",
            penalty_page=row.penalty_page,
            penalty_condition=row.penalty_condition,
            details=row.penalty_details_json or {},
        )
        if row.penalty_id
        else None
    )
    return RuleEvaluationSummarySchema(
        id=row.id,
        evaluation_run_id=row.evaluation_run_id,
        submission_id=row.submission_id,
        competition_id=row.competition_id,
        rule_id=row.rule_id,
        rule_title=row.rule_title,
        rule_category=row.rule_category,
        rule_policy_status=row.rule_policy_status,
        rulebook_page=row.rulebook_page,
        rule_number=row.rule_number,
        original_wording=row.original_wording,
        interpretation=row.interpretation,
        applicability=row.applicability,
        applicability_reason=row.applicability_reason,
        compliance_status=row.compliance_status,
        severity=row.severity,
        explanation=row.explanation,
        requires_human_review=row.requires_human_review,
        manual_review_action=row.manual_review_action,
        is_ambiguous=row.is_ambiguous,
        ambiguity_notes=row.ambiguity_notes,
        conflicting_rule_ids=list(row.conflicting_rule_ids_json or []),
        related_file_ids=list(row.related_file_ids_json or []),
        related_stages=list(row.related_stages_json or []),
        used_organizer_evidence="organizer_evidence" in (row.related_stages_json or []),
        penalty=penalty,
        latest_review_decision=row.latest_review_decision,
        evidence_count=evidence_count,
        review_count=review_count,
        evaluated_at=row.evaluated_at,
    )


def _compute_compliance_progress(
    stage5_run: Stage5Run | None,
    comp_run: ComplianceEvaluationRun | None,
) -> tuple[str, float, dict[str, str]]:
    steps = {
        "evidence_mapping": "pending",
        "rule_evaluation": "pending",
        "penalty_assessment": "pending",
        "report_generation": "pending",
    }

    if comp_run is None:
        if stage5_run is None:
            return ComplianceRunStatus.PENDING.value, 0.0, steps
        if stage5_run.status in (
            Stage5RunStatus.COMPLETED.value,
            Stage5RunStatus.COMPLETED_WITH_WARNINGS.value,
        ):
            return ComplianceRunStatus.QUEUED.value, 5.0, steps
        return ComplianceRunStatus.PENDING.value, 0.0, steps

    st = comp_run.evaluation_status
    if st == ComplianceRunStatus.QUEUED.value:
        return st, 5.0, steps
    if st == ComplianceRunStatus.EVALUATING.value:
        steps["evidence_mapping"] = "completed"
        steps["rule_evaluation"] = "in_progress"
        return st, 45.0, steps
    if st == ComplianceRunStatus.GENERATING_REPORT.value:
        steps["evidence_mapping"] = "completed"
        steps["rule_evaluation"] = "completed"
        steps["penalty_assessment"] = "completed"
        steps["report_generation"] = "in_progress"
        return st, 85.0, steps
    if st in (
        ComplianceRunStatus.COMPLETED.value,
        ComplianceRunStatus.COMPLETED_WITH_WARNINGS.value,
    ):
        for k in steps:
            steps[k] = "completed"
        return st, 100.0, steps
    if st == ComplianceRunStatus.FAILED.value:
        steps["evidence_mapping"] = "completed"
        steps["rule_evaluation"] = "failed"
        return st, 100.0, steps

    return st, 0.0, steps


def _refresh_reports_with_latest_reviews(
    db: Session,
    submission: Submission,
    run: ComplianceEvaluationRun,
    storage: StorageManager,
) -> None:
    """
    Re-render JSON and PDF compliance reports with the latest append-only HumanReview
    records while keeping the original automated findings immutable.
    """
    settings = get_settings()
    registry = get_rules_registry()
    competition = registry.get_competition(submission.competition_id)
    context = build_evaluation_context(
        db, submission, competition, storage=storage, settings=settings
    )

    rule_evals = list(
        db.scalars(
            select(RuleEvaluation)
            .where(RuleEvaluation.evaluation_run_id == run.id)
            .order_by(RuleEvaluation.rulebook_page.asc(), RuleEvaluation.rule_id.asc())
        ).all()
    )
    ev_by_id: dict[str, list[ComplianceEvidence]] = {r.id: [] for r in rule_evals}
    rev_by_id: dict[str, list[HumanReview]] = {r.id: [] for r in rule_evals}

    for ev in db.scalars(
        select(ComplianceEvidence)
        .where(ComplianceEvidence.evaluation_run_id == run.id)
        .order_by(ComplianceEvidence.created_at.asc())
    ).all():
        ev_by_id.setdefault(ev.rule_evaluation_id, []).append(ev)

    for rev in db.scalars(
        select(HumanReview)
        .where(HumanReview.evaluation_run_id == run.id)
        .order_by(HumanReview.reviewed_at.asc())
    ).all():
        rev_by_id.setdefault(rev.rule_evaluation_id, []).append(rev)

    report_data = build_compliance_report_json(
        context=context,
        run=run,
        rule_evaluations=rule_evals,
        evidence_by_rule_eval_id=ev_by_id,
        reviews_by_rule_eval_id=rev_by_id,
    )

    reports_dir = storage.submission_reports_dir(submission.id)
    reports_dir.mkdir(parents=True, exist_ok=True)

    json_disk = reports_dir / COMPLIANCE_JSON_REPORT_FILENAME
    json_disk.write_text(json.dumps(report_data, indent=2, default=str), encoding="utf-8")
    run.json_report_path = json_disk.relative_to(storage.root).as_posix()

    try:
        pdf_disk = reports_dir / COMPLIANCE_PDF_REPORT_FILENAME
        render_compliance_report_pdf(report_data, pdf_disk)
        run.pdf_report_path = pdf_disk.relative_to(storage.root).as_posix()
    except Exception:
        logger.warning(
            "Unable to refresh PDF report after human review; JSON report updated.",
            extra={"submission_id": submission.id},
        )
    db.commit()


@router.get(
    "/compliance/health",
    response_model=ComplianceHealthResponse,
    summary="Check Itch 6 compliance evaluation engine, rules registry, and PDF report readiness",
)
def get_compliance_health() -> ComplianceHealthResponse:
    settings = get_settings()
    rules_health = get_rules_registry().health_check()
    try:
        import reportlab  # noqa: F401

        pdf_available = True
        pdf_engine = f"reportlab {getattr(reportlab, 'Version', 'installed')}"
    except Exception:
        pdf_available = False
        pdf_engine = "unavailable"

    healthy = bool(
        settings.compliance_evaluation_enabled
        and rules_health.status == "healthy"
        and pdf_available
    )
    return ComplianceHealthResponse(
        status="healthy" if healthy else "degraded",
        compliance_evaluation_enabled=bool(settings.compliance_evaluation_enabled),
        auto_chain_after_stage5=bool(settings.compliance_auto_chain_after_stage5),
        ai_red_flag_threshold=float(settings.compliance_ai_red_flag_threshold),
        rules_registry_healthy=rules_health.status == "healthy",
        loaded_competitions=rules_health.loaded_competitions,
        total_rules=rules_health.total_rules,
        pdf_generator_available=pdf_available,
        pdf_generator_engine=pdf_engine,
        mandatory_disclaimer=MANDATORY_REPORT_DISCLAIMER,
    )


@router.post(
    "/submissions/{submission_id}/compliance/run",
    response_model=ComplianceTriggerResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Enqueue Itch 6 rule-based compliance evaluation and report generation",
)
def trigger_compliance_run(
    submission_id: str,
    db: Session = Depends(get_db),
) -> ComplianceTriggerResponse:
    submission = _get_submission_or_404(db, submission_id)
    if submission.status not in (
        SubmissionStatus.COMPLETED.value,
        SubmissionStatus.COMPLETED_WITH_WARNINGS.value,
    ):
        raise ComplianceNotReadyError(
            submission.id,
            f"Stage 1 has not completed (status='{submission.status}').",
            details={"stage1_status": submission.status},
        )

    try:
        job_id = enqueue_compliance_evaluation_job(submission.id)
    except Exception as exc:
        logger.exception(
            "Failed to enqueue compliance evaluation job",
            extra={"submission_id": submission.id},
        )
        raise SubmissionValidationError(
            "Background processing queue is unavailable for compliance evaluation.",
            status_code=503,
            error_code="queue_unavailable",
            details={"submission_id": submission.id},
        ) from exc

    db.add(
        ProcessingEvent(
            submission_id=submission.id,
            stage="compliance",
            event_type="compliance_job_enqueued",
            level="info",
            message=f"Queued Itch 6 compliance evaluation RQ job '{job_id}'.",
            details_json={"job_id": job_id},
        )
    )
    db.commit()

    return ComplianceTriggerResponse(
        submission_id=submission.id,
        job_id=job_id,
        status=ComplianceRunStatus.QUEUED.value,
        message="Itch 6 rule-based compliance evaluation job queued.",
    )


@router.post(
    "/submissions/{submission_id}/compliance/rerun",
    response_model=ComplianceTriggerResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Trigger a controlled compliance evaluation rerun incorporating updated organizer evidence",
)
def rerun_compliance_with_evidence(
    submission_id: str,
    sync: bool = Query(
        default=False,
        description="Run evaluation synchronously instead of enqueuing on RQ when true.",
    ),
    db: Session = Depends(get_db),
    storage: StorageManager = Depends(get_storage_manager),
) -> ComplianceTriggerResponse:
    """
    Create a new append-only ComplianceEvaluationRun (`run_number + 1`) using the latest
    organizer evidence without duplicating or corrupting earlier runs or human-review history.
    """
    submission = _get_submission_or_404(db, submission_id)
    if submission.status not in (
        SubmissionStatus.COMPLETED.value,
        SubmissionStatus.COMPLETED_WITH_WARNINGS.value,
    ):
        raise ComplianceNotReadyError(
            submission.id,
            f"Stage 1 has not completed (status='{submission.status}').",
            details={"stage1_status": submission.status},
        )

    if sync:
        evaluator = ComplianceEvaluator(
            storage=storage,
            rules_registry=get_rules_registry(),
            settings=get_settings(),
        )
        run = evaluator.evaluate_submission(db, submission.id, job_id="sync_evidence_rerun")
        audited = log_compliance_rerun_for_submission_evidence(
            db,
            submission=submission,
            job_id="sync_evidence_rerun",
            compliance_run_id=run.id,
        )
        db.commit()
        return ComplianceTriggerResponse(
            submission_id=submission.id,
            job_id="sync_evidence_rerun",
            status=run.evaluation_status,
            compliance_run_id=run.id,
            run_number=run.run_number,
            organizer_evidence_audited_count=audited,
            message=(
                f"Completed compliance rerun #{run.run_number} with updated organizer evidence "
                f"(overall_status='{run.overall_status}')."
            ),
        )

    try:
        job_id = enqueue_compliance_evaluation_job(submission.id)
    except Exception as exc:
        logger.exception(
            "Failed to enqueue compliance rerun job",
            extra={"submission_id": submission.id},
        )
        raise SubmissionValidationError(
            "Background processing queue is unavailable for compliance rerun.",
            status_code=503,
            error_code="queue_unavailable",
            details={"submission_id": submission.id},
        ) from exc

    audited = log_compliance_rerun_for_submission_evidence(
        db, submission=submission, job_id=job_id
    )
    db.add(
        ProcessingEvent(
            submission_id=submission.id,
            stage="compliance",
            event_type="compliance_rerun_enqueued",
            level="info",
            message=(
                f"Queued controlled compliance evaluation rerun RQ job '{job_id}' "
                f"with updated organizer evidence ({audited} evidence record(s) audited)."
            ),
            details_json={"job_id": job_id, "organizer_evidence_audited_count": audited},
        )
    )
    db.commit()

    return ComplianceTriggerResponse(
        submission_id=submission.id,
        job_id=job_id,
        status=ComplianceRunStatus.QUEUED.value,
        organizer_evidence_audited_count=audited,
        message=(
            "Controlled compliance evaluation rerun queued with updated organizer evidence. "
            "Previous runs and human review records remain immutable."
        ),
    )


@router.get(
    "/submissions/{submission_id}/compliance",
    response_model=ComplianceSummaryResponse,
    summary="Retrieve overall compliance evaluation summary for a submission",
)
def get_compliance_summary(
    submission_id: str,
    db: Session = Depends(get_db),
) -> ComplianceSummaryResponse:
    submission = _get_submission_or_404(db, submission_id)
    settings = get_settings()
    stage5_run = _get_latest_stage5_run(db, submission_id)
    comp_run = get_latest_compliance_run(db, submission_id)
    st, _, _ = _compute_compliance_progress(stage5_run, comp_run)

    events = list(
        db.scalars(
            select(ProcessingEvent)
            .where(
                ProcessingEvent.submission_id == submission_id,
                ProcessingEvent.stage == "compliance",
            )
            .order_by(ProcessingEvent.created_at.asc())
        ).all()
    )

    if comp_run is None:
        return ComplianceSummaryResponse(
            submission_id=submission.id,
            competition_id=submission.competition_id,
            competition_name=submission.competition_name,
            compliance_status=st,
            overall_status=OverallComplianceStatus.EVALUATION_INCOMPLETE.value,
            overall_status_reason="Compliance evaluation has not yet completed for this submission.",
            run=None,
            counts=ComplianceCountsSchema(
                total_rules_in_competition=0,
                total_applicable_rules=0,
                compliant_rules=0,
                confirmed_violations=0,
                potential_violations=0,
                manual_review_findings=0,
                not_verifiable_rules=0,
                not_applicable_rules=0,
                rules_requiring_human_review=0,
            ),
            json_report_ready=False,
            pdf_report_ready=False,
            pdf_report_download_url=None,
            json_report_download_url=None,
            mandatory_disclaimer=MANDATORY_REPORT_DISCLAIMER,
            events=[ProcessingEventSchema.model_validate(e) for e in events],
        )

    is_done = comp_run.evaluation_status in (
        ComplianceRunStatus.COMPLETED.value,
        ComplianceRunStatus.COMPLETED_WITH_WARNINGS.value,
    )
    json_ready = bool(is_done and comp_run.json_report_path)
    pdf_ready = bool(is_done and comp_run.pdf_report_path)
    scoring_meta = (comp_run.metadata_json or {}).get("scoring_methodology") or {}

    return ComplianceSummaryResponse(
        submission_id=submission.id,
        competition_id=submission.competition_id,
        competition_name=submission.competition_name,
        compliance_status=st,
        overall_status=comp_run.overall_status,
        overall_status_reason=comp_run.overall_status_reason,
        run=_to_run_schema(comp_run),
        counts=ComplianceCountsSchema(
            total_rules_in_competition=comp_run.total_rules_in_competition,
            total_applicable_rules=comp_run.total_applicable_rules,
            compliant_rules=comp_run.compliant_rules,
            confirmed_violations=comp_run.confirmed_violations,
            potential_violations=comp_run.potential_violations,
            manual_review_findings=comp_run.manual_review_findings,
            not_verifiable_rules=comp_run.not_verifiable_rules,
            not_applicable_rules=comp_run.not_applicable_rules,
            rules_requiring_human_review=comp_run.rules_requiring_human_review,
            deterministic_verified_denominator=int(
                scoring_meta.get("deterministic_verified_denominator", 0)
            ),
            deterministic_compliance_ratio=scoring_meta.get("deterministic_compliance_ratio"),
            verification_coverage_ratio=scoring_meta.get("verification_coverage_ratio"),
            methodology_note=str(scoring_meta.get("note", "")),
        ),
        json_report_ready=json_ready,
        pdf_report_ready=pdf_ready,
        pdf_report_download_url=(
            f"{settings.api_v1_prefix}/submissions/{submission.id}/compliance/report?format=pdf&download=true"
            if pdf_ready
            else None
        ),
        json_report_download_url=(
            f"{settings.api_v1_prefix}/submissions/{submission.id}/compliance/report?format=json&download=true"
            if json_ready
            else None
        ),
        mandatory_disclaimer=MANDATORY_REPORT_DISCLAIMER,
        events=[ProcessingEventSchema.model_validate(e) for e in events],
    )


@router.get(
    "/submissions/{submission_id}/compliance/progress",
    response_model=ComplianceProgressResponse,
    summary="Retrieve live Itch 6 compliance evaluation progress",
)
def get_compliance_progress(
    submission_id: str,
    db: Session = Depends(get_db),
) -> ComplianceProgressResponse:
    submission = _get_submission_or_404(db, submission_id)
    stage5_run = _get_latest_stage5_run(db, submission_id)
    comp_run = get_latest_compliance_run(db, submission_id)
    st, pct, steps = _compute_compliance_progress(stage5_run, comp_run)

    return ComplianceProgressResponse(
        submission_id=submission.id,
        evaluation_run_id=comp_run.id if comp_run else None,
        status=st,
        overall_status=(
            comp_run.overall_status
            if comp_run
            else OverallComplianceStatus.EVALUATION_INCOMPLETE.value
        ),
        current_operation=(
            comp_run.current_operation
            if comp_run
            else (
                "Queued for Itch 6 compliance evaluation"
                if st == ComplianceRunStatus.QUEUED.value
                else "Waiting for Stage 5 AI assessment to complete"
            )
        ),
        percentage_completion=pct,
        steps=steps,
        total_applicable_rules=comp_run.total_applicable_rules if comp_run else 0,
        compliant_rules=comp_run.compliant_rules if comp_run else 0,
        confirmed_violations=comp_run.confirmed_violations if comp_run else 0,
        potential_violations=comp_run.potential_violations if comp_run else 0,
        manual_review_findings=comp_run.manual_review_findings if comp_run else 0,
        not_verifiable_rules=comp_run.not_verifiable_rules if comp_run else 0,
        error_message=comp_run.error_message if comp_run else None,
        updated_at=(
            comp_run.updated_at
            if comp_run
            else (submission.updated_at or datetime.now(timezone.utc))
        ),
    )


@router.get(
    "/submissions/{submission_id}/compliance/rules",
    response_model=ComplianceRulesListResponse,
    summary="List paginated and filterable rule-by-rule compliance evaluations",
)
def list_compliance_rules(
    submission_id: str,
    compliance_status: str | None = Query(default=None, alias="status"),
    category: str | None = Query(default=None),
    severity: str | None = Query(default=None),
    applicability: str | None = Query(default=None),
    requires_human_review: bool | None = Query(default=None),
    search: str | None = Query(default=None, max_length=120),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
) -> ComplianceRulesListResponse:
    _get_submission_or_404(db, submission_id)
    run = _get_latest_compliance_run_or_404(db, submission_id)

    stmt = select(RuleEvaluation).where(
        RuleEvaluation.submission_id == submission_id,
        RuleEvaluation.evaluation_run_id == run.id,
    )
    if compliance_status:
        stmt = stmt.where(RuleEvaluation.compliance_status == compliance_status)
    if category:
        stmt = stmt.where(RuleEvaluation.rule_category == category)
    if severity:
        stmt = stmt.where(RuleEvaluation.severity == severity)
    if applicability:
        stmt = stmt.where(RuleEvaluation.applicability == applicability)
    if requires_human_review is not None:
        stmt = stmt.where(RuleEvaluation.requires_human_review.is_(requires_human_review))
    if search and search.strip():
        pat = f"%{search.strip()}%"
        stmt = stmt.where(
            or_(
                RuleEvaluation.rule_id.ilike(pat),
                RuleEvaluation.rule_title.ilike(pat),
                RuleEvaluation.original_wording.ilike(pat),
                RuleEvaluation.explanation.ilike(pat),
            )
        )

    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = list(
        db.scalars(
            stmt.order_by(
                RuleEvaluation.rulebook_page.asc(),
                RuleEvaluation.rule_id.asc(),
            )
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).all()
    )

    reval_ids = [r.id for r in rows]
    ev_counts: dict[str, int] = {}
    rev_counts: dict[str, int] = {}
    if reval_ids:
        for rid, cnt in db.execute(
            select(ComplianceEvidence.rule_evaluation_id, func.count(ComplianceEvidence.id))
            .where(ComplianceEvidence.rule_evaluation_id.in_(reval_ids))
            .group_by(ComplianceEvidence.rule_evaluation_id)
        ).all():
            ev_counts[str(rid)] = int(cnt)
        for rid, cnt in db.execute(
            select(HumanReview.rule_evaluation_id, func.count(HumanReview.id))
            .where(HumanReview.rule_evaluation_id.in_(reval_ids))
            .group_by(HumanReview.rule_evaluation_id)
        ).all():
            rev_counts[str(rid)] = int(cnt)

    return ComplianceRulesListResponse(
        submission_id=submission_id,
        evaluation_run_id=run.id,
        competition_id=run.competition_id,
        total=int(total),
        page=page,
        page_size=page_size,
        items=[
            _to_rule_eval_schema(
                row,
                evidence_count=ev_counts.get(row.id, 0),
                review_count=rev_counts.get(row.id, 0),
            )
            for row in rows
        ],
    )


@router.get(
    "/submissions/{submission_id}/compliance/rules/{rule_id:path}",
    response_model=RuleEvaluationDetailResponse,
    summary="Retrieve full details, traceable evidence, and human-review history for one rule",
)
def get_compliance_rule_detail(
    submission_id: str,
    rule_id: str,
    db: Session = Depends(get_db),
) -> RuleEvaluationDetailResponse:
    _get_submission_or_404(db, submission_id)
    run = _get_latest_compliance_run_or_404(db, submission_id)

    row = db.scalars(
        select(RuleEvaluation).where(
            RuleEvaluation.submission_id == submission_id,
            RuleEvaluation.evaluation_run_id == run.id,
            RuleEvaluation.rule_id == rule_id,
        )
    ).first()
    if row is None:
        raise RuleEvaluationNotFoundError(submission_id, rule_id)

    evidence = list(
        db.scalars(
            select(ComplianceEvidence)
            .where(ComplianceEvidence.rule_evaluation_id == row.id)
            .order_by(ComplianceEvidence.created_at.asc())
        ).all()
    )
    reviews = list(
        db.scalars(
            select(HumanReview)
            .where(HumanReview.rule_evaluation_id == row.id)
            .order_by(HumanReview.reviewed_at.asc())
        ).all()
    )

    return RuleEvaluationDetailResponse(
        submission_id=submission_id,
        rule_evaluation=_to_rule_eval_schema(
            row, evidence_count=len(evidence), review_count=len(reviews)
        ),
        evidence=[_to_evidence_schema(e) for e in evidence],
        reviews=[_to_review_schema(r) for r in reviews],
    )


@router.get(
    "/submissions/{submission_id}/compliance/report",
    summary="Retrieve or download the final compliance report (PDF for evaluators or JSON audit artefact)",
)
def get_compliance_report(
    submission_id: str,
    download: bool = Query(default=False),
    report_format: str | None = Query(default=None, alias="format", pattern="^(pdf|json)$"),
    db: Session = Depends(get_db),
    storage: StorageManager = Depends(get_storage_manager),
):
    _get_submission_or_404(db, submission_id)
    run = _get_latest_compliance_run_or_404(db, submission_id)

    # Default: JSON for inline API inspection; PDF when download=true unless format=json requested
    resolved_format = report_format or ("pdf" if download else "json")

    if resolved_format == "pdf":
        if not run.pdf_report_path:
            raise ComplianceReportNotFoundError(submission_id, fmt="pdf")
        disk_path = storage.safe_resolve_under(storage.root, run.pdf_report_path)
        if not disk_path.is_file():
            raise ComplianceReportNotFoundError(submission_id, fmt="pdf")
        return FileResponse(
            path=str(disk_path),
            media_type="application/pdf",
            filename=f"{submission_id}_{COMPLIANCE_PDF_REPORT_FILENAME}",
        )

    if not run.json_report_path:
        raise ComplianceReportNotFoundError(submission_id, fmt="json")
    disk_path = storage.safe_resolve_under(storage.root, run.json_report_path)
    if not disk_path.is_file():
        raise ComplianceReportNotFoundError(submission_id, fmt="json")

    if download:
        return FileResponse(
            path=str(disk_path),
            media_type="application/json",
            filename=f"{submission_id}_{COMPLIANCE_JSON_REPORT_FILENAME}",
        )

    payload = json.loads(disk_path.read_text(encoding="utf-8"))
    return JSONResponse(content=payload)


@router.post(
    "/submissions/{submission_id}/compliance/reviews",
    response_model=HumanReviewCreateResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Record an append-only human evaluator review decision without overwriting automated findings",
)
def create_human_review(
    submission_id: str,
    payload: HumanReviewCreateRequest,
    db: Session = Depends(get_db),
    storage: StorageManager = Depends(get_storage_manager),
) -> HumanReviewCreateResponse:
    submission = _get_submission_or_404(db, submission_id)
    review_row, rule_eval = record_human_review(
        db,
        submission_id=submission.id,
        rule_id=payload.rule_id,
        reviewer_decision=payload.reviewer_decision,
        reviewer_note=payload.reviewer_note,
        related_evidence_ids=payload.related_evidence_ids,
    )

    latest_run = get_latest_compliance_run(db, submission.id)
    if latest_run is not None:
        try:
            _refresh_reports_with_latest_reviews(db, submission, latest_run, storage)
        except Exception:
            logger.warning(
                "Could not refresh report artefacts after review; audit record is safely persisted.",
                extra={"submission_id": submission.id},
            )

    ev_count = (
        db.scalar(
            select(func.count(ComplianceEvidence.id)).where(
                ComplianceEvidence.rule_evaluation_id == rule_eval.id
            )
        )
        or 0
    )
    rev_count = (
        db.scalar(
            select(func.count(HumanReview.id)).where(
                HumanReview.rule_evaluation_id == rule_eval.id
            )
        )
        or 0
    )

    return HumanReviewCreateResponse(
        submission_id=submission.id,
        review=_to_review_schema(review_row),
        rule_evaluation=_to_rule_eval_schema(
            rule_eval, evidence_count=int(ev_count), review_count=int(rev_count)
        ),
        message=(
            f"Recorded human decision '{review_row.reviewer_decision}' for rule "
            f"'{rule_eval.rule_id}'. Automated status '{rule_eval.compliance_status}' preserved."
        ),
    )


@router.get(
    "/submissions/{submission_id}/compliance/reviews",
    response_model=HumanReviewsListResponse,
    summary="List append-only human evaluator review history for a submission",
)
def get_human_reviews(
    submission_id: str,
    rule_id: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
) -> HumanReviewsListResponse:
    _get_submission_or_404(db, submission_id)
    rows, total = list_human_reviews(
        db,
        submission_id=submission_id,
        rule_id=rule_id,
        page=page,
        page_size=page_size,
    )
    return HumanReviewsListResponse(
        submission_id=submission_id,
        total=total,
        page=page,
        page_size=page_size,
        items=[_to_review_schema(r) for r in rows],
    )
