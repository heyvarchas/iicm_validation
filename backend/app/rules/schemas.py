from pydantic import BaseModel, Field

from app.rules.models import (
    AIPolicy,
    AmbiguityRecord,
    CompetitionConfig,
    CompetitionRule,
    EventMode,
    ExtensionPolicyStatus,
    ExternalAssetPolicy,
    FileFormatPolicy,
    JudgingCriterion,
    NamingConventionConfig,
    PenaltySchedule,
    RuleStatus,
    ScreenshotRequirements,
    TeamConstraints,
    TimingConstraints,
)
from app.rules.provenance import RulebookSource


class CompetitionSummary(BaseModel):
    """Lightweight competition metadata for registry listing and selectors."""

    competition_id: str
    display_name: str
    short_code: str
    category: str
    cup_points: int
    event_type: str
    event_mode: EventMode
    description: str
    teams_per_iit: str
    participants_per_team: str
    duration: str
    submission_deadline: str | None = None
    rule_count: int
    ambiguity_count: int
    rulebook_pages: list[int]


class CompetitionListResponse(BaseModel):
    rulebook_title: str
    total: int
    competitions: list[CompetitionSummary]


class CompetitionDetailResponse(BaseModel):
    competition: CompetitionConfig


class CompetitionRequirementsResponse(BaseModel):
    competition_id: str
    display_name: str
    source: RulebookSource
    team_constraints: TeamConstraints
    timing: TimingConstraints
    file_formats: FileFormatPolicy
    naming_conventions: NamingConventionConfig
    external_assets: ExternalAssetPolicy
    ai_policy: AIPolicy
    screenshot_requirements: ScreenshotRequirements
    project_categories: list[str] = Field(default_factory=list)


class CompetitionRulesResponse(BaseModel):
    competition_id: str
    display_name: str
    source: RulebookSource
    total: int
    rules: list[CompetitionRule]


class CompetitionRuleResponse(BaseModel):
    competition_id: str
    display_name: str
    rule: CompetitionRule


class CompetitionPenaltiesResponse(BaseModel):
    competition_id: str
    display_name: str
    source: RulebookSource
    total: int
    penalties: list[PenaltySchedule]


class CompetitionJudgingCriteriaResponse(BaseModel):
    competition_id: str
    display_name: str
    source: RulebookSource
    total_weight_percent: int
    criteria: list[JudgingCriterion]


class AmbiguitiesResponse(BaseModel):
    total: int
    by_competition: dict[str, int]
    ambiguities: list[AmbiguityRecord]


class CompetitionHealthItem(BaseModel):
    competition_id: str
    display_name: str
    loaded: bool
    valid: bool
    rule_count: int
    ambiguity_count: int
    judging_weight_sum: int
    errors: list[str] = Field(default_factory=list)


class RulesHealthResponse(BaseModel):
    status: str
    rulebook_source_present: bool
    rulebook_source_path: str
    expected_competitions: int
    loaded_competitions: int
    total_rules: int
    total_ambiguities: int
    competitions: list[CompetitionHealthItem]
    errors: list[str] = Field(default_factory=list)


class ExtensionEvaluation(BaseModel):
    """Structured result when checking whether an extension is permitted for a competition."""

    competition_id: str
    extension: str
    policy_status: ExtensionPolicyStatus
    rule_status: RuleStatus
    software_dependent_source_allowed: bool
    reason: str
