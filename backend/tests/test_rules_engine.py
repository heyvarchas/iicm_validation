import copy

import pytest

from app.rules.loader import EXPECTED_COMPETITION_ORDER
from app.rules.models import (
    ExtensionPolicyStatus,
    RuleStatus,
)
from app.rules.provenance import InterpretationType
from app.rules.registry import RulesRegistry
from app.rules.validator import validate_competition_config


@pytest.fixture(scope="module")
def registry() -> RulesRegistry:
    return RulesRegistry()


def test_all_five_competitions_load_and_validate(registry: RulesRegistry) -> None:
    health = registry.health_check()
    assert health.status == "healthy"
    assert health.expected_competitions == 5
    assert health.loaded_competitions == 5
    assert health.errors == []

    loaded_ids = [item.competition_id for item in health.competitions]
    assert loaded_ids == list(EXPECTED_COMPETITION_ORDER)
    for item in health.competitions:
        assert item.loaded is True
        assert item.valid is True
        assert item.judging_weight_sum == 100
        assert item.errors == []


@pytest.mark.parametrize("competition_id", EXPECTED_COMPETITION_ORDER)
def test_every_rule_has_unique_id_and_complete_provenance(
    registry: RulesRegistry, competition_id: str
) -> None:
    cfg = registry.get_competition(competition_id)
    assert len(cfg.rules) > 0

    rule_ids = [rule.rule_id for rule in cfg.rules]
    assert len(rule_ids) == len(set(rule_ids)), f"Duplicate rule IDs in {competition_id}"

    allowed_pages = set(cfg.source.pages)
    for rule in cfg.rules:
        assert rule.rule_id.startswith(f"{competition_id}.")
        assert rule.provenance.competition_id == competition_id
        assert rule.provenance.page in allowed_pages
        assert rule.provenance.original_text.strip() != ""
        assert rule.provenance.structured_interpretation.strip() != ""
        assert rule.provenance.interpretation_type in set(InterpretationType)


@pytest.mark.parametrize("competition_id", EXPECTED_COMPETITION_ORDER)
def test_judging_criteria_weights_sum_to_100(
    registry: RulesRegistry, competition_id: str
) -> None:
    judging = registry.get_judging_criteria(competition_id)
    assert judging.total_weight_percent == 100
    assert sum(c.weight_percent for c in judging.criteria) == 100


@pytest.mark.parametrize("competition_id", EXPECTED_COMPETITION_ORDER)
def test_naming_conventions_extension_point_left_unset(
    registry: RulesRegistry, competition_id: str
) -> None:
    cfg = registry.get_competition(competition_id)
    assert cfg.naming_conventions.configured is False
    assert cfg.naming_conventions.status == RuleStatus.UNSPECIFIED
    assert cfg.naming_conventions.exact_patterns == []
    assert cfg.naming_conventions.regex_patterns == []
    assert cfg.naming_conventions.required_components == []


@pytest.mark.parametrize("competition_id", EXPECTED_COMPETITION_ORDER)
def test_conditional_rules_preserve_status_and_conditions(
    registry: RulesRegistry, competition_id: str
) -> None:
    cfg = registry.get_competition(competition_id)
    conditional_rules = [r for r in cfg.rules if r.status == RuleStatus.CONDITIONAL]
    assert len(conditional_rules) > 0
    for rule in conditional_rules:
        assert rule.status == RuleStatus.CONDITIONAL
        assert len(rule.conditions) > 0


def test_unspecified_extensions_are_never_interpreted_as_permitted(
    registry: RulesRegistry,
) -> None:
    # Photoshop Battle explicitly names .psd and .pdf; final image (.png/.jpg) is unspecified
    assert (
        registry.evaluate_file_extension("photoshop_battle", ".psd").policy_status
        == ExtensionPolicyStatus.EXPLICITLY_PERMITTED
    )
    assert (
        registry.evaluate_file_extension("photoshop_battle", "pdf").policy_status
        == ExtensionPolicyStatus.EXPLICITLY_PERMITTED
    )
    psb_png = registry.evaluate_file_extension("photoshop_battle", ".png")
    assert psb_png.policy_status == ExtensionPolicyStatus.UNSPECIFIED
    assert psb_png.rule_status == RuleStatus.UNSPECIFIED

    # 3D Sculpting Battle does not specify raw model or render extensions
    for ext in [".blend", ".ztl", ".obj", ".png"]:
        res = registry.evaluate_file_extension("3d_sculpting_battle", ext)
        assert res.policy_status == ExtensionPolicyStatus.UNSPECIFIED
        assert res.rule_status == RuleStatus.UNSPECIFIED

    # Graphic Design explicitly permits .psd, .ai, .jpeg, .zip; .png is unspecified
    for ext in [".psd", ".ai", ".jpeg", ".zip"]:
        assert (
            registry.evaluate_file_extension(
                "graphic_design_competition", ext
            ).policy_status
            == ExtensionPolicyStatus.EXPLICITLY_PERMITTED
        )
    assert (
        registry.evaluate_file_extension(
            "graphic_design_competition", ".png"
        ).policy_status
        == ExtensionPolicyStatus.UNSPECIFIED
    )

    # 3D Animation explicitly permits .mp4 and .zip; .blend/.mov remain unspecified
    assert (
        registry.evaluate_file_extension(
            "3d_animation_competition", ".mp4"
        ).policy_status
        == ExtensionPolicyStatus.EXPLICITLY_PERMITTED
    )
    assert (
        registry.evaluate_file_extension(
            "3d_animation_competition", ".mov"
        ).policy_status
        == ExtensionPolicyStatus.UNSPECIFIED
    )

    # Design Marathon explicitly permits .psd, .ai, .jpeg, .zip; .mp4/.fig are unspecified
    assert (
        registry.evaluate_file_extension("design_marathon", ".jpeg").policy_status
        == ExtensionPolicyStatus.EXPLICITLY_PERMITTED
    )
    assert (
        registry.evaluate_file_extension("design_marathon", ".mp4").policy_status
        == ExtensionPolicyStatus.UNSPECIFIED
    )


def test_photoshop_battle_configuration_matches_rulebook(registry: RulesRegistry) -> None:
    cfg = registry.get_competition("photoshop_battle")
    assert cfg.display_name == "Photoshop Battle"
    assert cfg.cup_points == 30
    assert cfg.source.pages == [1, 2]
    assert cfg.team_constraints.teams_per_iit_max == 1
    assert cfg.team_constraints.participants_per_team_max == 3
    assert cfg.timing.duration_hours == 6.0
    assert cfg.ai_policy.status == RuleStatus.PROHIBITED
    assert cfg.external_assets.status == RuleStatus.PROHIBITED
    assert cfg.screenshot_requirements.minimum_count == 12
    assert cfg.screenshot_requirements.capture_window_minutes == 1.0
    assert cfg.screenshot_requirements.submission_window_minutes == 2.0
    assert cfg.screenshot_requirements.delay_penalty_points == 2.5

    # Verify PDF-specific Rule 4 write-up word limit penalty exists
    penalty_ids = {p.penalty_id for p in cfg.penalties}
    assert "photoshop_battle.penalty_writeup_word_limit" in penalty_ids
    assert "photoshop_battle.penalty_late_submission" in penalty_ids
    assert "photoshop_battle.penalty_missing_screenshots" in penalty_ids

    weights = {c.name: c.weight_percent for c in cfg.judging_criteria}
    assert weights == {
        "Technical Skill": 30,
        "Creativity": 30,
        "Concept and Uniqueness": 30,
        "Write-up": 10,
    }


def test_3d_sculpting_battle_preserves_declaration_ambiguities(
    registry: RulesRegistry,
) -> None:
    cfg = registry.get_competition("3d_sculpting_battle")
    assert cfg.display_name == "3D Sculpting Battle"
    assert cfg.source.pages == [3, 4]
    assert cfg.team_constraints.participants_per_team_min == 1
    assert cfg.team_constraints.participants_per_team_max == 2
    assert cfg.external_assets.status == RuleStatus.AMBIGUOUS
    assert cfg.external_assets.ambiguity_flag is True
    assert cfg.external_assets.declaration_required is None

    # Contradictory clauses on pages 3 and 4 must both be preserved
    rule_7 = registry.get_rule(
        "3d_sculpting_battle", "3d_sculpting_battle.external_brushes_and_declaration"
    ).rule
    rule_18 = registry.get_rule(
        "3d_sculpting_battle", "3d_sculpting_battle.declaration_omission_dq"
    ).rule
    assert rule_7.status == RuleStatus.AMBIGUOUS
    assert rule_18.status == RuleStatus.AMBIGUOUS
    assert "only external brushes to be declared" in rule_18.provenance.original_text
    assert rule_7.rule_id in rule_18.conflicting_rule_ids

    weights = {c.name: c.weight_percent for c in cfg.judging_criteria}
    assert weights == {
        "Model Detailing": 40,
        "Creativity": 30,
        "Orientation": 30,
    }


def test_graphic_design_configuration_matches_rulebook(registry: RulesRegistry) -> None:
    cfg = registry.get_competition("graphic_design_competition")
    assert cfg.display_name == "Graphic Design Competition"
    assert cfg.source.pages == [5, 6]
    assert cfg.team_constraints.teams_per_iit_max == 2
    assert cfg.team_constraints.participants_per_team_max == 1
    assert cfg.screenshot_requirements.daily_form_open_minutes == 45
    assert cfg.external_assets.status == RuleStatus.UNSPECIFIED
    assert cfg.ai_policy.status == RuleStatus.PROHIBITED

    no_typo = registry.get_rule(
        "graphic_design_competition", "graphic_design_competition.no_typography"
    ).rule
    assert no_typo.status == RuleStatus.PROHIBITED

    # Boundary overlap at 5 missed screenshots is flagged as ambiguous
    missing_pen = next(
        p for p in cfg.penalties if p.category == "missing_screenshots"
    )
    assert missing_pen.ambiguity_flag is True
    assert missing_pen.tiers[0].max_value == 5
    assert missing_pen.tiers[1].min_value == 5

    weights = {c.name: c.weight_percent for c in cfg.judging_criteria}
    assert weights == {
        "Creativity and Concept": 35,
        "Finishing": 20,
        "Aesthetics": 30,
        "Utility and Incorporation of Theme": 15,
    }


def test_3d_animation_preserves_p7_p8_conflict_and_duplicate_penalty_tier(
    registry: RulesRegistry,
) -> None:
    cfg = registry.get_competition("3d_animation_competition")
    assert cfg.display_name == "3D Animation Competition"
    assert cfg.source.pages == [7, 8, 9]
    assert cfg.team_constraints.participants_per_team_max is None
    assert cfg.screenshot_requirements.daily_form_open_minutes == 30
    assert cfg.external_assets.status == RuleStatus.AMBIGUOUS
    assert cfg.external_assets.ambiguity_flag is True

    # Verify both Page 7 prohibition and Page 8 conditional permission exist separately
    p7_rule = registry.get_rule(
        "3d_animation_competition",
        "3d_animation_competition.no_external_material_general",
    ).rule
    p8_rule = registry.get_rule(
        "3d_animation_competition",
        "3d_animation_competition.external_assets_conditional",
    ).rule
    assert p7_rule.provenance.page == 7
    assert p8_rule.provenance.page == 8
    assert p8_rule.status == RuleStatus.CONDITIONAL
    assert p8_rule.ambiguity_flag is True
    assert p7_rule.rule_id in p8_rule.conflicting_rule_ids

    # Verify Page 8 Rule 13 duplicate tier c is preserved and flagged
    missing_pen = next(
        p for p in cfg.penalties if p.category == "missing_screenshots"
    )
    assert missing_pen.ambiguity_flag is True
    assert len(missing_pen.tiers) == 3

    # Late submission uses 15-minute tiers up to 45 minutes
    late_pen = next(p for p in cfg.penalties if p.category == "late_submission")
    assert [t.max_value for t in late_pen.tiers] == [15, 30, 45, None]
    assert late_pen.tiers[-1].action == "submission_rejected"

    weights = {c.name: c.weight_percent for c in cfg.judging_criteria}
    assert weights == {
        "Creativity and Concept": 30,
        "Lighting and Texturing": 25,
        "Animation Technique": 30,
        "Technical Execution of Simulations": 15,
    }


def test_design_marathon_configuration_matches_rulebook(registry: RulesRegistry) -> None:
    cfg = registry.get_competition("design_marathon")
    assert cfg.display_name == "Design Marathon"
    assert cfg.cup_points == 50
    assert cfg.source.pages == [10, 11]
    assert cfg.team_constraints.participants_per_team_max == 6
    assert cfg.timing.duration_hours == 24.0
    assert cfg.external_assets.status == RuleStatus.ALLOWED
    assert cfg.ai_policy.status == RuleStatus.PROHIBITED
    assert cfg.screenshot_requirements.minimum_count == 18
    assert cfg.screenshot_requirements.per_laptop_minimum == 3
    assert cfg.screenshot_requirements.per_project_minimum == 3
    assert len(cfg.project_categories) == 10

    late_pen = next(p for p in cfg.penalties if p.category == "late_submission")
    assert [t.max_value for t in late_pen.tiers] == [15, 30, 45, None]

    weights = {c.name: c.weight_percent for c in cfg.judging_criteria}
    assert weights == {
        "Creativity and Concept": 30,
        "Aesthetics": 30,
        "Finishing": 20,
        "Utility and Incorporation of Theme": 20,
    }


def test_validator_rejects_invalid_configurations(registry: RulesRegistry) -> None:
    base = registry.get_competition("photoshop_battle")

    # 1. Judging weights not summing to 100
    bad_weights = copy.deepcopy(base)
    bad_weights.judging_criteria[0].weight_percent = 50
    errors = validate_competition_config(bad_weights)
    assert any("sum to 100%" in err for err in errors)

    # 2. Unspecified extension policy must never be allowed
    bad_ext_policy = copy.deepcopy(base)
    bad_ext_policy.file_formats.unspecified_extensions_policy = RuleStatus.ALLOWED
    errors = validate_competition_config(bad_ext_policy)
    assert any("unspecified_extensions_policy" in err for err in errors)

    # 3. Duplicate rule IDs rejected
    dup_rule = copy.deepcopy(base)
    dup_rule.rules.append(copy.deepcopy(dup_rule.rules[0]))
    errors = validate_competition_config(dup_rule)
    assert any("Duplicate rule_id" in err for err in errors)
