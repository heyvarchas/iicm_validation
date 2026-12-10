from fastapi import APIRouter, Depends, Query

from app.rules.registry import RulesRegistry, get_rules_registry
from app.rules.schemas import AmbiguitiesResponse, RulesHealthResponse

router = APIRouter(prefix="/rules", tags=["Rules Engine"])


@router.get(
    "/ambiguities",
    response_model=AmbiguitiesResponse,
    summary="List unresolved or ambiguous rulebook interpretations",
    description="Returns all preserved ambiguities, contradictory clauses, and manual-review flags across competitions (or filtered to a single competition).",
)
def list_rule_ambiguities(
    competition_id: str | None = Query(
        default=None,
        description="Optional competition ID to filter ambiguities.",
    ),
    registry: RulesRegistry = Depends(get_rules_registry),
) -> AmbiguitiesResponse:
    return registry.list_ambiguities(competition_id=competition_id)


@router.get(
    "/health",
    response_model=RulesHealthResponse,
    summary="Rules engine load and validation health",
    description="Verifies that all five competition YAML configurations load cleanly and pass Pydantic + semantic schema validation.",
)
def get_rules_health(
    registry: RulesRegistry = Depends(get_rules_registry),
) -> RulesHealthResponse:
    return registry.health_check()
