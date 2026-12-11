from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.exceptions import ComplianceNotFoundError, RuleEvaluationNotFoundError
from app.models.compliance import (
    ComplianceEvaluationRun,
    HumanReview,
    HumanReviewDecision,
    RuleEvaluation,
)
from app.models.submission import ProcessingEvent


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def get_latest_compliance_run(
    db: Session, submission_id: str
) -> ComplianceEvaluationRun | None:
    return db.scalars(
        select(ComplianceEvaluationRun)
        .where(ComplianceEvaluationRun.submission_id == submission_id)
        .order_by(ComplianceEvaluationRun.run_number.desc())
        .limit(1)
    ).first()


def record_human_review(
    db: Session,
    *,
    submission_id: str,
    rule_id: str,
    reviewer_decision: HumanReviewDecision,
    reviewer_note: str = "",
    related_evidence_ids: list[str] | None = None,
) -> tuple[HumanReview, RuleEvaluation]:
    """
    Append an immutable human evaluator decision for a rule evaluation.

    CRITICAL GUARANTEES:
    - Original automated `RuleEvaluation.compliance_status` is NEVER modified or overwritten.
    - Every human decision is stored as a separate append-only `HumanReview` audit row
      capturing `previous_decision` and `automated_status_snapshot`.
    - Complete decision history is preserved across repeated reviews.
    """
    latest_run = get_latest_compliance_run(db, submission_id)
    if latest_run is None:
        raise ComplianceNotFoundError(submission_id)

    rule_eval = db.scalars(
        select(RuleEvaluation).where(
            RuleEvaluation.evaluation_run_id == latest_run.id,
            RuleEvaluation.submission_id == submission_id,
            RuleEvaluation.rule_id == rule_id,
        )
    ).first()
    if rule_eval is None:
        raise RuleEvaluationNotFoundError(submission_id, rule_id)

    previous_decision = rule_eval.latest_review_decision
    now = _utc_now()

    review_row = HumanReview(
        rule_evaluation_id=rule_eval.id,
        evaluation_run_id=latest_run.id,
        submission_id=submission_id,
        rule_id=rule_eval.rule_id,
        reviewer_decision=reviewer_decision.value,
        previous_decision=previous_decision,
        reviewer_note=(reviewer_note or "").strip(),
        related_evidence_ids_json=list(related_evidence_ids or []),
        automated_status_snapshot=rule_eval.compliance_status,
        reviewed_at=now,
        created_at=now,
    )
    db.add(review_row)

    # Update ONLY the separate human-review tracking field; NEVER touch `compliance_status`!
    rule_eval.latest_review_decision = reviewer_decision.value

    db.add(
        ProcessingEvent(
            submission_id=submission_id,
            stage="compliance",
            event_type="human_review_recorded",
            level="info",
            message=(
                f"Recorded human evaluator decision '{reviewer_decision.value}' "
                f"(previous: '{previous_decision}') for rule '{rule_eval.rule_id}'. "
                f"Original automated status '{rule_eval.compliance_status}' preserved."
            ),
            details_json={
                "rule_id": rule_eval.rule_id,
                "rule_evaluation_id": rule_eval.id,
                "previous_decision": previous_decision,
                "reviewer_decision": reviewer_decision.value,
                "automated_status_preserved": rule_eval.compliance_status,
            },
        )
    )
    db.commit()
    db.refresh(review_row)
    db.refresh(rule_eval)
    return review_row, rule_eval


def list_human_reviews(
    db: Session,
    *,
    submission_id: str,
    rule_id: str | None = None,
    evaluation_run_id: str | None = None,
    page: int = 1,
    page_size: int = 50,
) -> tuple[list[HumanReview], int]:
    """Return paginated append-only human review history for a submission."""
    stmt = select(HumanReview).where(HumanReview.submission_id == submission_id)
    if rule_id:
        stmt = stmt.where(HumanReview.rule_id == rule_id)
    if evaluation_run_id:
        stmt = stmt.where(HumanReview.evaluation_run_id == evaluation_run_id)

    all_rows = list(
        db.scalars(stmt.order_by(HumanReview.reviewed_at.desc(), HumanReview.created_at.desc())).all()
    )
    total = len(all_rows)
    start = (page - 1) * page_size
    return all_rows[start : start + page_size], total
