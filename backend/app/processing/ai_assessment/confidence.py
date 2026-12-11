from dataclasses import dataclass

from app.models.stage5 import AssessmentStatus
from app.processing.ai_assessment.models import MetricRecord
from app.processing.ai_assessment.scoring import ScoreAggregationResult


@dataclass(frozen=True)
class SufficiencyDecision:
    """Outcome of evaluating whether collected evidence supports a numerical score."""

    status: AssessmentStatus
    allow_score: bool
    reason: str


def evaluate_evidence_sufficiency(
    *,
    metrics: list[MetricRecord],
    aggregation: ScoreAggregationResult,
    min_independent_groups: int = 2,
    allow_single_high_reliability: bool = True,
    domain_note: str = "",
) -> SufficiencyDecision:
    """
    Determine whether the measured dimensions provide sufficient, defensible evidence
    to report an indicator score, or whether the assessment must return
    `insufficient_evidence` with NO numerical score.

    Rules:
    - Never fabricate a score when contributing metrics are absent.
    - Weak/observational-only metrics never satisfy evidence sufficiency.
    - Either `min_independent_groups` distinct correlation groups must contribute,
      OR (when `allow_single_high_reliability=True`) at least one high-reliability
      dimension (e.g., direct C2PA/embedded AI provenance or a configured ML detector)
      must contribute.
    """
    if aggregation.overall_score is None or aggregation.independent_groups_count == 0:
        base_reason = (
            "No sufficiently reliable contributing indicators were found to compute a "
            "defensible AI-generation indicator score."
        )
        if domain_note:
            base_reason = f"{base_reason} {domain_note}"
        return SufficiencyDecision(
            status=AssessmentStatus.INSUFFICIENT_EVIDENCE,
            allow_score=False,
            reason=base_reason,
        )

    high_reliability_groups = [
        g for g in aggregation.group_aggregates if g.highest_reliability == "high"
    ]
    medium_or_high_groups = [
        g
        for g in aggregation.group_aggregates
        if g.highest_reliability in ("high", "medium")
    ]

    if allow_single_high_reliability and high_reliability_groups:
        return SufficiencyDecision(
            status=AssessmentStatus.ASSESSED,
            allow_score=True,
            reason=(
                f"Assessed using {aggregation.independent_groups_count} independent evidence "
                f"group(s), including {len(high_reliability_groups)} high-reliability source(s)."
            ),
        )

    if len(medium_or_high_groups) >= min_independent_groups:
        return SufficiencyDecision(
            status=AssessmentStatus.ASSESSED,
            allow_score=True,
            reason=(
                f"Assessed using {len(medium_or_high_groups)} independent forensic/analytical "
                f"dimension group(s) (minimum required: {min_independent_groups})."
            ),
        )

    reason = (
        f"Only {len(medium_or_high_groups)} independent reliable evidence group(s) "
        f"were available (minimum required: {min_independent_groups}); returning "
        "insufficient_evidence rather than an unsupported percentage."
    )
    if domain_note:
        reason = f"{reason} {domain_note}"
    return SufficiencyDecision(
        status=AssessmentStatus.INSUFFICIENT_EVIDENCE,
        allow_score=False,
        reason=reason,
    )
