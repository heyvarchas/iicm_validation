import pytest

from app.models.stage5 import AssessmentStatus, ScoreClassification
from app.processing.ai_assessment.confidence import evaluate_evidence_sufficiency
from app.processing.ai_assessment.models import MetricRecord, RED_FLAG_WARNING
from app.processing.ai_assessment.scoring import aggregate_metrics, classify_score


@pytest.mark.parametrize(
    ("score", "expected_cls", "expected_red_flag"),
    [
        (0.0, ScoreClassification.LOW_INDICATION, False),
        (30.0, ScoreClassification.LOW_INDICATION, False),
        (30.1, ScoreClassification.LIMITED_INDICATION, False),
        (31.0, ScoreClassification.LIMITED_INDICATION, False),
        (50.0, ScoreClassification.LIMITED_INDICATION, False),
        (50.1, ScoreClassification.ELEVATED_INDICATION, False),
        (51.0, ScoreClassification.ELEVATED_INDICATION, False),
        (70.0, ScoreClassification.ELEVATED_INDICATION, False),  # Exact 70% MUST NOT red-flag
        (70.1, ScoreClassification.HIGH_INDICATION, True),       # Strictly >70% triggers RED FLAG
        (95.0, ScoreClassification.HIGH_INDICATION, True),
        (100.0, ScoreClassification.HIGH_INDICATION, True),
    ],
)
def test_exact_scoring_bands_and_red_flag_threshold(
    score: float,
    expected_cls: ScoreClassification,
    expected_red_flag: bool,
) -> None:
    cls, red_flag, warning = classify_score(score)
    assert cls == expected_cls
    assert red_flag is expected_red_flag
    if expected_red_flag:
        assert warning == RED_FLAG_WARNING
    else:
        assert warning is None


def test_missing_and_invalid_scores_return_unclassified_without_red_flag() -> None:
    for val in (None, float("nan"), float("inf")):
        cls, red_flag, warning = classify_score(val)
        assert cls is None
        assert red_flag is False
        assert warning is None


def test_correlated_metrics_are_not_double_counted() -> None:
    """
    Adding multiple correlated high-scoring metrics in the SAME correlation_group
    must collapse into ONE group with capped weight rather than overpowering an
    independent low-scoring group.
    """
    # Baseline: 1 low independent metric (weight=1.0, score=10) + 1 high metric (weight=1.0, score=90) -> 50.0
    m_low = MetricRecord(
        metric_name="independent_low",
        metric_category="spatial",
        correlation_group="spatial_group",
        indicator_score=10.0,
        weight=1.0,
        reliability="medium",
        contributes_to_score=True,
    )
    m_high_1 = MetricRecord(
        metric_name="correlated_det_1",
        metric_category="ml_detector",
        correlation_group="ml_image_detectors",
        indicator_score=90.0,
        weight=1.0,
        reliability="high",
        contributes_to_score=True,
    )
    base_agg = aggregate_metrics([m_low, m_high_1])
    assert base_agg.overall_score == pytest.approx(50.0, abs=0.1)
    assert base_agg.independent_groups_count == 2

    # Now add 4 more correlated detectors in the EXACT SAME group `ml_image_detectors`!
    correlated_extras = [
        MetricRecord(
            metric_name=f"correlated_det_{i}",
            metric_category="ml_detector",
            correlation_group="ml_image_detectors",
            indicator_score=90.0,
            weight=1.0,
            reliability="high",
            contributes_to_score=True,
        )
        for i in range(2, 6)
    ]
    multi_agg = aggregate_metrics([m_low, m_high_1, *correlated_extras])
    # Must STILL have only 2 independent groups and exact same 50.0 score (no double-counting!)
    assert multi_agg.independent_groups_count == 2
    assert multi_agg.overall_score == pytest.approx(50.0, abs=0.1)
    ml_group = next(g for g in multi_agg.group_aggregates if g.correlation_group == "ml_image_detectors")
    assert ml_group.double_counting_prevented is True
    assert ml_group.effective_weight == pytest.approx(1.0)


def test_observational_only_metrics_produce_insufficient_evidence_and_no_score() -> None:
    obs_metrics = [
        MetricRecord(
            metric_name="missing_metadata",
            metric_category="metadata",
            correlation_group="observational",
            indicator_score=None,
            weight=0.0,
            reliability="observational",
            contributes_to_score=False,
        ),
        MetricRecord(
            metric_name="polygon_count",
            metric_category="geometry",
            correlation_group="observational",
            metric_value_num=50000.0,
            indicator_score=None,
            weight=0.0,
            reliability="observational",
            contributes_to_score=False,
        ),
    ]
    agg = aggregate_metrics(obs_metrics)
    assert agg.overall_score is None
    assert agg.classification is None
    assert agg.red_flag is False

    decision = evaluate_evidence_sufficiency(metrics=obs_metrics, aggregation=agg)
    assert decision.status == AssessmentStatus.INSUFFICIENT_EVIDENCE
    assert decision.allow_score is False


def test_single_weak_group_fails_sufficiency_when_two_independent_groups_required() -> None:
    single_medium = [
        MetricRecord(
            metric_name="only_one_metric",
            metric_category="frequency_domain",
            correlation_group="frequency_domain_hf",
            indicator_score=45.0,
            weight=1.0,
            reliability="medium",
            contributes_to_score=True,
        )
    ]
    agg = aggregate_metrics(single_medium)
    decision = evaluate_evidence_sufficiency(
        metrics=single_medium,
        aggregation=agg,
        min_independent_groups=2,
        allow_single_high_reliability=True,
    )
    assert decision.status == AssessmentStatus.INSUFFICIENT_EVIDENCE
    assert decision.allow_score is False
