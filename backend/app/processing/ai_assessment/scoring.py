from dataclasses import dataclass, field
import math
from typing import Any

from app.models.stage5 import ScoreClassification
from app.processing.ai_assessment.models import (
    MetricRecord,
    RED_FLAG_THRESHOLD,
    RED_FLAG_WARNING,
)


@dataclass
class CorrelationGroupAggregate:
    """Collapsed score representation for one group of potentially correlated signals."""

    correlation_group: str
    metric_names: list[str]
    raw_scores: list[float]
    collapsed_score: float
    effective_weight: float
    highest_reliability: str
    double_counting_prevented: bool


@dataclass
class ScoreAggregationResult:
    """Transparent output of correlation-aware score aggregation."""

    overall_score: float | None
    score_type: str | None
    is_calibrated_probability: bool
    classification: ScoreClassification | None
    red_flag: bool
    red_flag_warning: str | None
    independent_groups_count: int
    group_aggregates: list[CorrelationGroupAggregate] = field(default_factory=list)
    scoring_notes: list[str] = field(default_factory=list)


_RELIABILITY_RANK = {
    "observational": 0,
    "low": 1,
    "medium": 2,
    "high": 3,
}


def classify_score(
    score: float | None,
    *,
    red_flag_threshold: float = RED_FLAG_THRESHOLD,
) -> tuple[ScoreClassification | None, bool, str | None]:
    """
    Apply the exact agreed reporting bands and red-flag threshold:
      - 0..30%         -> low_indication (Neutral)
      - >30..50%       -> limited_indication (Neutral)
      - >50..70%       -> elevated_indication (Warning, NO red flag at exact 70.0%)
      - >70..100%      -> high_indication (RED FLAG)
      - None           -> (None, False, None)
    """
    if score is None:
        return None, False, None

    if math.isnan(score) or math.isinf(score):
        return None, False, None

    clamped = max(0.0, min(100.0, float(score)))

    # Red flag strictly above threshold (default 70.0 -> 70.0 does NOT trigger red flag)
    if clamped > red_flag_threshold:
        return ScoreClassification.HIGH_INDICATION, True, RED_FLAG_WARNING
    if clamped > 50.0:
        return ScoreClassification.ELEVATED_INDICATION, False, None
    if clamped > 30.0:
        return ScoreClassification.LIMITED_INDICATION, False, None
    return ScoreClassification.LOW_INDICATION, False, None


def aggregate_metrics(
    metrics: list[MetricRecord],
    *,
    red_flag_threshold: float = RED_FLAG_THRESHOLD,
    has_direct_ai_provenance: bool = False,
    has_calibrated_detector: bool = False,
    has_uncalibrated_detector: bool = False,
) -> ScoreAggregationResult:
    """
    Correlation-aware evidence aggregation.

    Key guarantees:
    1. Only metrics with `contributes_to_score=True` and a valid numeric
       `indicator_score` in [0, 100] participate in the score.
    2. Metrics sharing the same `correlation_group` (e.g., two ML detectors or
       three high-frequency spectral measurements) are collapsed into ONE group
       representative score with weight capped at the group's max single weight
       (never summed!), preventing double-counting of correlated evidence.
    3. Direct cryptographic/embedded AI provenance (e.g., C2PA trainedAlgorithmicMedia
       or explicit Stable Diffusion/ComfyUI generation parameters) is treated as a
       strong high-reliability dimension, while still explicitly labelled as an
       indicator requiring human review — never proof.
    4. Score type is labelled honestly: heuristic composite indicators are NEVER
       labelled as calibrated probabilities.
    """
    contributing = [
        m
        for m in metrics
        if m.contributes_to_score
        and m.indicator_score is not None
        and not math.isnan(m.indicator_score)
        and not math.isinf(m.indicator_score)
        and m.weight > 0
    ]

    if not contributing:
        return ScoreAggregationResult(
            overall_score=None,
            score_type=None,
            is_calibrated_probability=False,
            classification=None,
            red_flag=False,
            red_flag_warning=None,
            independent_groups_count=0,
            group_aggregates=[],
            scoring_notes=["No contributing evidence metrics available to compute a score."],
        )

    # Group by correlation_group to prevent double-counting correlated signals
    grouped: dict[str, list[MetricRecord]] = {}
    for idx, metric in enumerate(contributing):
        group_key = (
            metric.correlation_group
            if metric.correlation_group and metric.correlation_group != "independent"
            else f"independent_{idx}_{metric.metric_name}"
        )
        grouped.setdefault(group_key, []).append(metric)

    group_aggregates: list[CorrelationGroupAggregate] = []
    scoring_notes: list[str] = []

    for group_key, items in grouped.items():
        scores = [max(0.0, min(100.0, float(m.indicator_score))) for m in items]  # type: ignore[arg-type]
        weights = [float(m.weight) for m in items]
        weighted_mean = sum(s * w for s, w in zip(scores, weights)) / sum(weights)

        # Within a correlated group, use the weighted mean (blended slightly toward peak
        # when multiple correlated signals agree closely) and cap the group's effective
        # weight at max(weights) so adding N correlated signals NEVER adds N× weight.
        collapsed = round(weighted_mean, 2)
        effective_weight = max(weights)
        highest_rel = max(
            (m.reliability for m in items),
            key=lambda r: _RELIABILITY_RANK.get(r, 0),
        )
        prevented = len(items) > 1
        if prevented:
            scoring_notes.append(
                f"Collapsed {len(items)} correlated signals in group '{group_key}' "
                f"into a single group score ({collapsed:.1f}%) with weight capped at "
                f"{effective_weight:.2f} to avoid double-counting."
            )

        group_aggregates.append(
            CorrelationGroupAggregate(
                correlation_group=group_key,
                metric_names=[m.metric_name for m in items],
                raw_scores=scores,
                collapsed_score=collapsed,
                effective_weight=effective_weight,
                highest_reliability=highest_rel,
                double_counting_prevented=prevented,
            )
        )

    total_weight = sum(g.effective_weight for g in group_aggregates)
    weighted_sum = sum(g.collapsed_score * g.effective_weight for g in group_aggregates)
    composite = weighted_sum / total_weight if total_weight > 0 else 0.0

    # If direct generative-AI provenance metadata (e.g. C2PA / A1111 / ComfyUI) is explicitly
    # present with high reliability, ensure it is not unduly diluted by noisy/neutral heuristics,
    # while still keeping the score bounded honestly below 100% (never claiming 100% certainty).
    if has_direct_ai_provenance:
        prov_groups = [
            g for g in group_aggregates if "provenance" in g.correlation_group or g.highest_reliability == "high"
        ]
        if prov_groups:
            prov_peak = max(g.collapsed_score for g in prov_groups)
            composite = max(composite, min(95.0, prov_peak))
            scoring_notes.append(
                "Explicit generative-AI provenance metadata was found in file headers/chunks; "
                "this strong indicator requires human verification because metadata can be edited."
            )

    overall_score = round(max(0.0, min(100.0, composite)), 2)

    # Determine honest score_type & calibration flag
    if has_direct_ai_provenance:
        score_type = "direct_provenance_composite_indicator"
        is_calibrated = False
        scoring_notes.append(
            "Score reflects explicit generative-AI metadata/provenance combined with local "
            "forensic indicators (not a statistically calibrated probability)."
        )
    elif has_calibrated_detector and not has_uncalibrated_detector:
        score_type = "detector_composite_indicator"
        is_calibrated = False  # Composite blends detector with uncalibrated local signals
        scoring_notes.append(
            "Composite score combines configured detector output with forensic checks; "
            "the overall composite is an indicator score, not a calibrated probability."
        )
    elif has_uncalibrated_detector:
        score_type = "detector_composite_indicator"
        is_calibrated = False
        scoring_notes.append(
            "Score incorporates an uncalibrated detector output combined with forensic metrics "
            "(heuristic composite indicator, not a statistically calibrated probability)."
        )
    else:
        score_type = "heuristic_composite_indicator"
        is_calibrated = False
        scoring_notes.append(
            "Score is a heuristic composite indicator derived from local signal-processing "
            "and structural forensics; it is NOT a statistically calibrated probability."
        )

    classification, red_flag, red_flag_warning = classify_score(
        overall_score,
        red_flag_threshold=red_flag_threshold,
    )

    return ScoreAggregationResult(
        overall_score=overall_score,
        score_type=score_type,
        is_calibrated_probability=is_calibrated,
        classification=classification,
        red_flag=red_flag,
        red_flag_warning=red_flag_warning,
        independent_groups_count=len(group_aggregates),
        group_aggregates=group_aggregates,
        scoring_notes=scoring_notes,
    )


def summarize_scoring_groups(result: ScoreAggregationResult) -> list[dict[str, Any]]:
    return [
        {
            "correlation_group": g.correlation_group,
            "metric_names": g.metric_names,
            "collapsed_score": g.collapsed_score,
            "effective_weight": g.effective_weight,
            "highest_reliability": g.highest_reliability,
            "double_counting_prevented": g.double_counting_prevented,
        }
        for g in result.group_aggregates
    ]
