from fastapi import APIRouter, Depends, Query

from app.rules.models import RuleCategory, RuleStatus
from app.rules.registry import RulesRegistry, get_rules_registry
from app.rules.schemas import (
    CompetitionDetailResponse,
    CompetitionJudgingCriteriaResponse,
    CompetitionListResponse,
    CompetitionPenaltiesResponse,
    CompetitionRequirementsResponse,
    CompetitionRuleResponse,
    CompetitionRulesResponse,
)

router = APIRouter(prefix="/competitions", tags=["Competitions"])


@router.get(
    "",
    response_model=CompetitionListResponse,
    summary="List all Digital Arts Cup competitions",
    description="Returns all five official Inter IIT Cultural Meet 9.0 Digital Arts Cup competitions and summary metadata.",
)
def list_competitions(
    registry: RulesRegistry = Depends(get_rules_registry),
) -> CompetitionListResponse:
    return registry.list_competitions()


@router.get(
    "/{competition_id}",
    response_model=CompetitionDetailResponse,
    summary="Get complete competition configuration",
    description="Returns the full structured rules engine configuration, provenance, penalties, judging criteria, and ambiguities for a single competition.",
)
def get_competition(
    competition_id: str,
    registry: RulesRegistry = Depends(get_rules_registry),
) -> CompetitionDetailResponse:
    config = registry.get_competition(competition_id)
    return CompetitionDetailResponse(competition=config)


@router.get(
    "/{competition_id}/requirements",
    response_model=CompetitionRequirementsResponse,
    summary="Get submission and file format requirements",
    description="Returns team constraints, timing, deliverables, file format policies, naming placeholder, external asset policy, AI policy, and screenshot requirements.",
)
def get_competition_requirements(
    competition_id: str,
    registry: RulesRegistry = Depends(get_rules_registry),
) -> CompetitionRequirementsResponse:
    return registry.get_requirements(competition_id)


@router.get(
    "/{competition_id}/rules",
    response_model=CompetitionRulesResponse,
    summary="List all rules for a competition",
    description="Returns every encoded rule for the selected competition with status, conditions, and official rulebook provenance. Optionally filter by category or status.",
)
def get_competition_rules(
    competition_id: str,
    category: RuleCategory | None = Query(default=None),
    status: RuleStatus | None = Query(default=None),
    registry: RulesRegistry = Depends(get_rules_registry),
) -> CompetitionRulesResponse:
    return registry.get_rules(competition_id, category=category, status=status)


@router.get(
    "/{competition_id}/rules/{rule_id}",
    response_model=CompetitionRuleResponse,
    summary="Get a specific rule by ID",
    description="Returns a single individually addressable competition rule with its status and source provenance.",
)
def get_competition_rule(
    competition_id: str,
    rule_id: str,
    registry: RulesRegistry = Depends(get_rules_registry),
) -> CompetitionRuleResponse:
    return registry.get_rule(competition_id, rule_id)


@router.get(
    "/{competition_id}/penalties",
    response_model=CompetitionPenaltiesResponse,
    summary="Get penalty schedules for a competition",
    description="Returns all structured penalty schedules (late submission, missing screenshots, delays, word limits, and disqualification triggers).",
)
def get_competition_penalties(
    competition_id: str,
    registry: RulesRegistry = Depends(get_rules_registry),
) -> CompetitionPenaltiesResponse:
    return registry.get_penalties(competition_id)


@router.get(
    "/{competition_id}/judging-criteria",
    response_model=CompetitionJudgingCriteriaResponse,
    summary="Get judging criteria and weights",
    description="Returns the official judging criteria and percentage weights (validated to sum to 100%).",
)
def get_competition_judging_criteria(
    competition_id: str,
    registry: RulesRegistry = Depends(get_rules_registry),
) -> CompetitionJudgingCriteriaResponse:
    return registry.get_judging_criteria(competition_id)
