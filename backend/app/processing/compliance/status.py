from dataclasses import dataclass

from app.models.compliance import (
    OverallComplianceStatus,
    RuleComplianceStatus,
)
from app.processing.compliance.base import RuleEvaluationDraft


@dataclass(frozen=True)
class ComplianceCountsSummary:
    """Transparent, non-misleading count breakdown across all competition rules."""

    total_rules_in_competition: int
    total_applicable_rules: int
    compliant_rules: int
    confirmed_violations: int
    potential_violations: int
    manual_review_findings: int
    not_verifiable_rules: int
    not_applicable_rules: int
    rules_requiring_human_review: int

    # Explicitly documented methodology for optional deterministic verification ratio
    deterministic_verified_denominator: int
    deterministic_compliance_ratio: float | None
    verification_coverage_ratio: float | None
    methodology_note: str


@dataclass(frozen=True)
class OverallStatusResult:
    overall_status: OverallComplianceStatus
    reason: str
    counts: ComplianceCountsSummary


def compute_counts(drafts: list[RuleEvaluationDraft]) -> ComplianceCountsSummary:
    """Count findings cleanly without treating manual-review or unverified items as violations."""
    total_in_comp = len(drafts)
    compliant = sum(1 for d in drafts if d.compliance_status == RuleComplianceStatus.COMPLIANT)
    violations = sum(1 for d in drafts if d.compliance_status == RuleComplianceStatus.VIOLATION)
    potential = sum(
        1 for d in drafts if d.compliance_status == RuleComplianceStatus.POTENTIAL_VIOLATION
    )
    manual = sum(1 for d in drafts if d.compliance_status == RuleComplianceStatus.MANUAL_REVIEW)
    not_verifiable = sum(
        1 for d in drafts if d.compliance_status == RuleComplianceStatus.NOT_VERIFIABLE
    )
    not_applicable = sum(
        1 for d in drafts if d.compliance_status == RuleComplianceStatus.NOT_APPLICABLE
    )
    requiring_review = sum(1 for d in drafts if d.requires_human_review)

    total_applicable = total_in_comp - not_applicable

    det_denom = compliant + violations
    det_ratio = round((compliant / det_denom) * 100.0, 1) if det_denom > 0 else None
    cov_ratio = (
        round((det_denom / total_applicable) * 100.0, 1) if total_applicable > 0 else None
    )

    methodology_note = (
        "Status counts are reported directly without collapsing manual-review or unverified "
        "findings into violations. When shown, deterministic_compliance_ratio = compliant / "
        "(compliant + confirmed_violations), and verification_coverage_ratio = (compliant + "
        "confirmed_violations) / total_applicable_rules."
    )

    return ComplianceCountsSummary(
        total_rules_in_competition=total_in_comp,
        total_applicable_rules=total_applicable,
        compliant_rules=compliant,
        confirmed_violations=violations,
        potential_violations=potential,
        manual_review_findings=manual,
        not_verifiable_rules=not_verifiable,
        not_applicable_rules=not_applicable,
        rules_requiring_human_review=requiring_review,
        deterministic_verified_denominator=det_denom,
        deterministic_compliance_ratio=det_ratio,
        verification_coverage_ratio=cov_ratio,
        methodology_note=methodology_note,
    )


def determine_overall_status(
    drafts: list[RuleEvaluationDraft],
    *,
    stage1_available: bool,
    has_non_critical_observations: bool = False,
    evaluation_failed: bool = False,
) -> OverallStatusResult:
    """
    Determine the canonical OverallComplianceStatus using explicit, documented precedence:

    Precedence order:
    1. `evaluation_incomplete` — evaluation errored, Stage 1 is unavailable, or zero applicable rules evaluated.
    2. `non_compliant` — at least one confirmed `violation` exists.
    3. `potential_violations` — zero confirmed violations, at least one `potential_violation` exists.
    4. `requires_review` — zero violations/potential violations, at least one `manual_review` finding,
       at least one finding flagging `requires_human_review`, OR significant applicable rules remain
       `not_verifiable` (>=25% of applicable rules or >=2 unverified applicable rules).
    5. `compliant_with_observations` — zero violations, potential violations, or manual-review findings,
       but minor unverified items (1 non-critical rule) or operational observations (e.g. temporary IIT code 37) exist.
    6. `compliant` — ALL applicable rules have sufficient evidence of compliance (`compliant == total_applicable`),
       with zero violations, zero potential violations, zero manual-review findings, and zero unverified rules.
    """
    counts = compute_counts(drafts)

    if evaluation_failed or not stage1_available or counts.total_applicable_rules == 0:
        reason = (
            "Compliance evaluation is incomplete because prerequisite Stage 1 results are unavailable "
            "or no applicable competition rules could be evaluated."
        )
        return OverallStatusResult(
            overall_status=OverallComplianceStatus.EVALUATION_INCOMPLETE,
            reason=reason,
            counts=counts,
        )

    if counts.confirmed_violations > 0:
        return OverallStatusResult(
            overall_status=OverallComplianceStatus.NON_COMPLIANT,
            reason=(
                f"{counts.confirmed_violations} confirmed rule violation(s) established from "
                f"available evidence (plus {counts.potential_violations} potential violation(s) "
                f"and {counts.manual_review_findings} manual-review item(s))."
            ),
            counts=counts,
        )

    if counts.potential_violations > 0:
        return OverallStatusResult(
            overall_status=OverallComplianceStatus.POTENTIAL_VIOLATIONS,
            reason=(
                f"No confirmed violations were established, but {counts.potential_violations} "
                "potential violation(s) require human evaluator determination before any misconduct "
                "or penalty decision is made."
            ),
            counts=counts,
        )

    significant_unverified = counts.not_verifiable_rules >= 2 or (
        counts.total_applicable_rules > 0
        and (counts.not_verifiable_rules / counts.total_applicable_rules) >= 0.25
    )

    if (
        counts.manual_review_findings > 0
        or counts.rules_requiring_human_review > 0
        or significant_unverified
    ):
        parts: list[str] = []
        if counts.manual_review_findings > 0:
            parts.append(f"{counts.manual_review_findings} rule(s) require manual review")
        if counts.not_verifiable_rules > 0:
            parts.append(f"{counts.not_verifiable_rules} applicable rule(s) could not be verified automatically")
        return OverallStatusResult(
            overall_status=OverallComplianceStatus.REQUIRES_REVIEW,
            reason=(
                "No confirmed or potential violations were detected automatically, however "
                f"{' and '.join(parts)}; submission cannot be marked fully compliant without human review."
            ),
            counts=counts,
        )

    if counts.not_verifiable_rules > 0 or has_non_critical_observations:
        return OverallStatusResult(
            overall_status=OverallComplianceStatus.COMPLIANT_WITH_OBSERVATIONS,
            reason=(
                f"{counts.compliant_rules} of {counts.total_applicable_rules} applicable rule(s) "
                "satisfied with no violations or manual-review flags, with minor non-critical "
                "observations noted."
            ),
            counts=counts,
        )

    return OverallStatusResult(
        overall_status=OverallComplianceStatus.COMPLIANT,
        reason=(
            f"All {counts.compliant_rules} applicable competition rule(s) have sufficient "
            "supporting evidence of compliance."
        ),
        counts=counts,
    )
