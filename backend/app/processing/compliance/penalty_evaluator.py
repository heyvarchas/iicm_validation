import math
from typing import Any

from app.models.compliance import RuleComplianceStatus
from app.processing.compliance.base import PenaltyReference
from app.rules.models import CompetitionConfig, CompetitionRule, PenaltySchedule, RuleStatus

# Explicit rule_id -> penalty_id links matching the centralized Itch 2 YAML definitions.
# Every penalty_id MUST exist inside CompetitionConfig.penalties (never invented!).
_RULE_TO_PENALTY_ID: dict[str, str] = {
    # Photoshop Battle
    "photoshop_battle.writeup_word_limit": "photoshop_battle.penalty_writeup_word_limit",
    "photoshop_battle.screenshot_delay_penalty": "photoshop_battle.penalty_screenshot_delay",
    "photoshop_battle.missing_screenshot_penalties": "photoshop_battle.penalty_missing_screenshots",
    "photoshop_battle.screenshot_cadence": "photoshop_battle.penalty_missing_screenshots",
    "photoshop_battle.late_submission_penalties": "photoshop_battle.penalty_late_submission",
    "photoshop_battle.external_assets_prohibition": "photoshop_battle.penalty_external_assets_dq",
    "photoshop_battle.external_asset_definition": "photoshop_battle.penalty_external_assets_dq",
    # 3D Sculpting Battle
    "3d_sculpting_battle.screenshot_delay_penalty": "3d_sculpting_battle.penalty_screenshot_delay",
    "3d_sculpting_battle.missing_screenshot_penalties": "3d_sculpting_battle.penalty_missing_screenshots",
    "3d_sculpting_battle.screenshot_cadence": "3d_sculpting_battle.penalty_missing_screenshots",
    "3d_sculpting_battle.declaration_omission_dq": "3d_sculpting_battle.penalty_declaration_omission_dq",
    "3d_sculpting_battle.external_brushes_and_declaration": "3d_sculpting_battle.penalty_declaration_omission_dq",
    "3d_sculpting_battle.late_submission_penalties": "3d_sculpting_battle.penalty_late_submission",
    # Online Graphic Design
    "graphic_design_competition.missing_screenshot_penalties": "graphic_design_competition.penalty_missing_screenshots",
    "graphic_design_competition.daily_screenshots": "graphic_design_competition.penalty_missing_screenshots",
    "graphic_design_competition.late_submission_penalties": "graphic_design_competition.penalty_late_submission",
    "graphic_design_competition.plagiarism_dq": "graphic_design_competition.penalty_plagiarism_dq",
    # Online 3D Animation
    "3d_animation_competition.missing_screenshot_penalties": "3d_animation_competition.penalty_missing_screenshots",
    "3d_animation_competition.daily_screenshots": "3d_animation_competition.penalty_missing_screenshots",
    "3d_animation_competition.late_submission_penalties": "3d_animation_competition.penalty_late_submission",
    "3d_animation_competition.base_animation_retention": "3d_animation_competition.penalty_base_animation_mismatch",
    "3d_animation_competition.plagiarism_dq": "3d_animation_competition.penalty_plagiarism_dq",
    # Design Marathon
    "design_marathon.missing_screenshot_penalties": "design_marathon.penalty_missing_screenshots",
    "design_marathon.screenshot_count": "design_marathon.penalty_missing_screenshots",
    "design_marathon.late_submission_penalties": "design_marathon.penalty_late_submission",
    "design_marathon.plagiarism_dq": "design_marathon.penalty_plagiarism_dq",
}


def find_penalty_for_rule(
    competition: CompetitionConfig,
    rule: CompetitionRule,
) -> PenaltySchedule | None:
    """Resolve the official PenaltySchedule from the centralized rules registry for a rule."""
    by_id = {p.penalty_id: p for p in competition.penalties}
    mapped_id = _RULE_TO_PENALTY_ID.get(rule.rule_id)
    if mapped_id and mapped_id in by_id:
        return by_id[mapped_id]

    # Fallback: match by exact same rulebook page & rule number if present
    for p in competition.penalties:
        if (
            p.provenance.page == rule.provenance.page
            and p.provenance.rule_number
            and rule.provenance.rule_number
            and p.provenance.rule_number == rule.provenance.rule_number
        ):
            return p
    return None


def _match_unambiguous_tier(
    schedule: PenaltySchedule,
    observed_value: float,
) -> tuple[dict[str, Any] | None, str | None]:
    """
    Match an observed numeric quantity against an unambiguous PenaltySchedule.
    Returns (matched_tier_info, note). Never guesses when tiers overlap or are ambiguous.
    """
    if schedule.ambiguity_flag or schedule.status == RuleStatus.AMBIGUOUS:
        return None, (
            "Penalty calculation withheld because the rulebook penalty schedule is flagged as "
            f"ambiguous: {schedule.ambiguity_notes or 'requires human evaluator determination.'}"
        )

    matched = []
    for tier in schedule.tiers:
        if tier.action == "progressive_continuation":
            continue
        low_ok = True
        if tier.min_value is not None:
            low_ok = observed_value >= tier.min_value if tier.min_inclusive else observed_value > tier.min_value
        high_ok = True
        if tier.max_value is not None:
            high_ok = observed_value <= tier.max_value if tier.max_inclusive else observed_value < tier.max_value
        if low_ok and high_ok:
            matched.append(tier)

    if len(matched) == 1:
        t = matched[0]
        return (
            {
                "tier_label": t.label,
                "points_deducted": t.points_deducted,
                "action": t.action,
                "observed_value": observed_value,
                "unit": schedule.unit,
                "calculated_automatically": True,
            },
            None,
        )

    if len(matched) > 1:
        return None, (
            f"Observed value {observed_value} {schedule.unit} matches multiple overlapping penalty "
            "tiers in the rulebook; human evaluator review is required."
        )

    # Exact progressive continuation for explicit word-limit 5-word brackets (PSB Rule 4)
    if (
        schedule.penalty_id == "photoshop_battle.penalty_writeup_word_limit"
        and schedule.progressive_continuation
        and observed_value > 10
    ):
        brackets = int(math.ceil(observed_value / 5.0))
        return (
            {
                "tier_label": f"{int(observed_value)} extra words (progressive +1 pt per 5 extra words)",
                "points_deducted": float(brackets),
                "action": "point_deduction",
                "observed_value": observed_value,
                "unit": schedule.unit,
                "calculated_automatically": True,
                "formula_note": schedule.continuation_formula_note,
            },
            None,
        )

    return None, (
        f"Observed value {observed_value} {schedule.unit} falls outside explicitly enumerated "
        "fixed penalty tiers; human evaluator review is required."
    )


def evaluate_penalty_reference(
    competition: CompetitionConfig,
    rule: CompetitionRule,
    compliance_status: RuleComplianceStatus,
    *,
    observed_numeric_excess: float | None = None,
    condition_override: str | None = None,
) -> PenaltyReference | None:
    """
    Build a transparent PenaltyReference strictly grounded in CompetitionConfig.penalties.

    Rules enforced:
    - Never invents penalties when the rulebook does not specify one.
    - Never infers disqualification from a warning or potential violation.
    - Never adds together penalties across rules.
    - Separates observed technical issues, potential violations, confirmed violations,
      rulebook-specified penalties, and final human decisions.
    """
    schedule = find_penalty_for_rule(competition, rule)
    if schedule is None:
        return None

    tiers_payload = [
        {
            "label": t.label,
            "min_value": t.min_value,
            "max_value": t.max_value,
            "points_deducted": t.points_deducted,
            "action": t.action,
            "notes": t.notes,
        }
        for t in schedule.tiers
    ]

    is_confirmed_violation = compliance_status == RuleComplianceStatus.VIOLATION
    requires_human_determination = (
        schedule.ambiguity_flag
        or schedule.status == RuleStatus.AMBIGUOUS
        or not is_confirmed_violation
        or schedule.category == "disqualification_trigger"
    )

    calculated_tier: dict[str, Any] | None = None
    calculation_note: str | None = None

    if is_confirmed_violation and observed_numeric_excess is not None and observed_numeric_excess > 0:
        calculated_tier, calculation_note = _match_unambiguous_tier(
            schedule, observed_numeric_excess
        )
        if calculated_tier is not None and not schedule.ambiguity_flag:
            requires_human_determination = False
    elif not is_confirmed_violation:
        calculation_note = (
            "No penalty is applied automatically because this finding is not a confirmed rule "
            f"violation (status: '{compliance_status.value}'). Listed for evaluator reference only."
        )
    elif schedule.category == "disqualification_trigger":
        calculation_note = (
            "Disqualification triggers specified in the rulebook always require final confirmation "
            "by a human evaluator."
        )
    else:
        calculation_note = (
            "Rulebook penalty schedule is linked for reference; insufficient deterministic numerical "
            "evidence to compute a specific deduction automatically."
        )

    if condition_override:
        condition = condition_override
    elif schedule.provenance.structured_interpretation:
        condition = schedule.provenance.structured_interpretation
    else:
        condition = f"Applies per rulebook page {schedule.provenance.page} ({schedule.name})."

    return PenaltyReference(
        penalty_id=schedule.penalty_id,
        penalty_name=schedule.name,
        penalty_wording=schedule.provenance.original_text,
        penalty_page=schedule.provenance.page,
        penalty_condition=condition,
        penalty_details={
            "category": schedule.category,
            "unit": schedule.unit,
            "schedule_status": schedule.status.value,
            "progressive_continuation": schedule.progressive_continuation,
            "continuation_formula_note": schedule.continuation_formula_note,
            "ambiguity_flag": schedule.ambiguity_flag,
            "ambiguity_notes": schedule.ambiguity_notes,
            "tiers": tiers_payload,
            "matched_tier": calculated_tier,
            "calculation_note": calculation_note,
            "requires_human_determination": requires_human_determination,
            "applied_to_confirmed_violation": bool(is_confirmed_violation),
        },
    )
