import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.rules.loader import EXPECTED_COMPETITION_ORDER
from app.rules.schemas import (
    AmbiguitiesResponse,
    CompetitionDetailResponse,
    CompetitionJudgingCriteriaResponse,
    CompetitionListResponse,
    CompetitionPenaltiesResponse,
    CompetitionRequirementsResponse,
    CompetitionRuleResponse,
    CompetitionRulesResponse,
    RulesHealthResponse,
)

client = TestClient(app)


def test_list_competitions_endpoint_matches_schema() -> None:
    response = client.get("/api/v1/competitions")
    assert response.status_code == 200
    parsed = CompetitionListResponse.model_validate(response.json())
    assert parsed.total == 5
    assert [c.competition_id for c in parsed.competitions] == list(
        EXPECTED_COMPETITION_ORDER
    )


@pytest.mark.parametrize("competition_id", EXPECTED_COMPETITION_ORDER)
def test_all_competition_endpoints_match_pydantic_schemas(
    competition_id: str,
) -> None:
    detail_resp = client.get(f"/api/v1/competitions/{competition_id}")
    assert detail_resp.status_code == 200
    detail = CompetitionDetailResponse.model_validate(detail_resp.json())
    assert detail.competition.competition_id == competition_id

    req_resp = client.get(f"/api/v1/competitions/{competition_id}/requirements")
    assert req_resp.status_code == 200
    reqs = CompetitionRequirementsResponse.model_validate(req_resp.json())
    assert reqs.competition_id == competition_id

    rules_resp = client.get(f"/api/v1/competitions/{competition_id}/rules")
    assert rules_resp.status_code == 200
    rules_payload = CompetitionRulesResponse.model_validate(rules_resp.json())
    assert rules_payload.total == len(rules_payload.rules)
    assert rules_payload.total > 0

    first_rule_id = rules_payload.rules[0].rule_id
    single_rule_resp = client.get(
        f"/api/v1/competitions/{competition_id}/rules/{first_rule_id}"
    )
    assert single_rule_resp.status_code == 200
    single_rule = CompetitionRuleResponse.model_validate(single_rule_resp.json())
    assert single_rule.rule.rule_id == first_rule_id

    penalties_resp = client.get(f"/api/v1/competitions/{competition_id}/penalties")
    assert penalties_resp.status_code == 200
    penalties = CompetitionPenaltiesResponse.model_validate(penalties_resp.json())
    assert penalties.total > 0

    judging_resp = client.get(
        f"/api/v1/competitions/{competition_id}/judging-criteria"
    )
    assert judging_resp.status_code == 200
    judging = CompetitionJudgingCriteriaResponse.model_validate(judging_resp.json())
    assert judging.total_weight_percent == 100


def test_rules_filtering_by_status_and_category() -> None:
    response = client.get(
        "/api/v1/competitions/3d_animation_competition/rules",
        params={"status": "ambiguous"},
    )
    assert response.status_code == 200
    payload = CompetitionRulesResponse.model_validate(response.json())
    assert payload.total >= 2
    assert all(rule.status == "ambiguous" for rule in payload.rules)


def test_unknown_competition_returns_404_across_all_endpoints() -> None:
    endpoints = [
        "/api/v1/competitions/nonexistent_event",
        "/api/v1/competitions/nonexistent_event/requirements",
        "/api/v1/competitions/nonexistent_event/rules",
        "/api/v1/competitions/nonexistent_event/rules/some_rule",
        "/api/v1/competitions/nonexistent_event/penalties",
        "/api/v1/competitions/nonexistent_event/judging-criteria",
    ]
    for path in endpoints:
        response = client.get(path)
        assert response.status_code == 404, f"Expected 404 for {path}, got {response.status_code}"
        body = response.json()
        assert body["error_code"] == "competition_not_found"


def test_unknown_rule_id_returns_404() -> None:
    response = client.get(
        "/api/v1/competitions/photoshop_battle/rules/photoshop_battle.does_not_exist"
    )
    assert response.status_code == 404
    body = response.json()
    assert body["error_code"] == "rule_not_found"


def test_ambiguities_endpoint_returns_preserved_conflicts() -> None:
    response = client.get("/api/v1/rules/ambiguities")
    assert response.status_code == 200
    payload = AmbiguitiesResponse.model_validate(response.json())
    assert payload.total >= 8

    amb_ids = {item.ambiguity_id for item in payload.ambiguities}
    assert "3d_sculpting_battle.amb_external_assets_and_brushes_declaration" in amb_ids
    assert "3d_animation_competition.amb_external_asset_conflict_p7_p8" in amb_ids
    assert "3d_animation_competition.amb_missing_screenshot_duplicate_tier" in amb_ids

    # Filter by competition
    filtered = client.get(
        "/api/v1/rules/ambiguities",
        params={"competition_id": "3d_sculpting_battle"},
    )
    assert filtered.status_code == 200
    filtered_payload = AmbiguitiesResponse.model_validate(filtered.json())
    assert all(
        item.competition_id == "3d_sculpting_battle"
        for item in filtered_payload.ambiguities
    )


def test_rules_health_endpoint_reports_healthy() -> None:
    response = client.get("/api/v1/rules/health")
    assert response.status_code == 200
    payload = RulesHealthResponse.model_validate(response.json())
    assert payload.status == "healthy"
    assert payload.loaded_competitions == 5
    assert payload.expected_competitions == 5
    assert payload.errors == []
