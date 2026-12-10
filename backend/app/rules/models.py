from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.rules.provenance import RuleProvenance, RulebookSource


class RuleStatus(StrEnum):
    """
    Canonical rule compliance/policy status.

    Missing or unstated information MUST be represented as `unspecified` (never `allowed`).
    Conflicting clauses MUST be represented as `ambiguous` or `requires_manual_review`.
    """

    ALLOWED = "allowed"
    PROHIBITED = "prohibited"
    CONDITIONAL = "conditional"
    UNSPECIFIED = "unspecified"
    AMBIGUOUS = "ambiguous"
    REQUIRES_MANUAL_REVIEW = "requires_manual_review"


class RuleCategory(StrEnum):
    """Logical groupings for competition rules."""

    EVENT_DETAILS = "event_details"
    SUBMISSION_REQUIREMENTS = "submission_requirements"
    FILE_FORMAT = "file_format"
    FILE_NAMING = "file_naming"
    CONTENT_RESTRICTION = "content_restriction"
    EXTERNAL_ASSETS = "external_assets"
    AI_POLICY = "ai_policy"
    SOFTWARE_HARDWARE = "software_hardware"
    SCREENSHOT_REQUIREMENTS = "screenshot_requirements"
    TIMING_AND_DEADLINE = "timing_and_deadline"
    PENALTIES = "penalties"
    JUDGING = "judging"
    PLAGIARISM_AND_INTEGRITY = "plagiarism_and_integrity"


class EventMode(StrEnum):
    """High-level execution mode of a Digital Arts Cup event."""

    LIVE_GROUP = "live_group"
    OFFLINE_GROUP = "offline_group"
    ONLINE_INDIVIDUAL = "online_individual"
    ONLINE_GROUP = "online_group"


class ExtensionPolicyStatus(StrEnum):
    """Three-way classification for file extensions queried against a competition."""

    EXPLICITLY_PERMITTED = "explicitly_permitted"
    EXPLICITLY_PROHIBITED = "explicitly_prohibited"
    UNSPECIFIED = "unspecified"


def _normalize_extension(ext: str) -> str:
    cleaned = ext.strip().lower()
    if not cleaned:
        raise ValueError("File extension must not be empty.")
    if not cleaned.startswith("."):
        cleaned = f".{cleaned}"
    return cleaned


class CompetitionRule(BaseModel):
    """Single addressable rule entry with status, structured parameters, and provenance."""

    model_config = ConfigDict(extra="forbid")

    rule_id: str = Field(..., min_length=3)
    title: str = Field(..., min_length=1)
    category: RuleCategory
    status: RuleStatus
    summary: str = Field(..., min_length=1)
    conditions: list[str] = Field(default_factory=list)
    parameters: dict[str, Any] = Field(default_factory=dict)
    provenance: RuleProvenance
    ambiguity_flag: bool = False
    ambiguity_reason: str | None = None
    conflicting_rule_ids: list[str] = Field(default_factory=list)
    requires_manual_review: bool = False


class TeamConstraints(BaseModel):
    """Team and participant limits per IIT."""

    model_config = ConfigDict(extra="forbid")

    teams_per_iit_min: int = Field(..., ge=1)
    teams_per_iit_max: int = Field(..., ge=1)
    teams_per_iit_display: str
    participants_per_team_min: int | None = Field(default=None, ge=1)
    participants_per_team_max: int | None = Field(
        default=None,
        ge=1,
        description="Null when the rulebook explicitly specifies 'No Limit'.",
    )
    participants_display: str
    provenance: RuleProvenance


class TimingConstraints(BaseModel):
    """Event duration, theme disclosure, and submission deadline metadata."""

    model_config = ConfigDict(extra="forbid")

    duration_display: str
    duration_hours: float | None = Field(default=None, gt=0)
    theme_disclosure: str | None = None
    submission_deadline: str | None = None
    submission_deadline_status: RuleStatus = RuleStatus.UNSPECIFIED
    submission_channel: str | None = None
    notes: str | None = None
    provenance: RuleProvenance


class DeliverableRequirement(BaseModel):
    """Individual required or optional artifact in a competition submission."""

    model_config = ConfigDict(extra="forbid")

    deliverable_id: str = Field(..., min_length=1)
    name: str = Field(..., min_length=1)
    required: bool
    status: RuleStatus
    description: str
    permitted_extensions: list[str] = Field(default_factory=list)
    prohibited_extensions: list[str] = Field(default_factory=list)
    extension_status: RuleStatus
    extension_notes: str | None = None
    packaging_location: str | None = None
    provenance: RuleProvenance

    @field_validator("permitted_extensions", "prohibited_extensions")
    @classmethod
    def normalize_extensions(cls, value: list[str]) -> list[str]:
        return [_normalize_extension(ext) for ext in value]


class FileFormatPolicy(BaseModel):
    """
    Structured file format requirements distinguishing explicitly permitted,
    explicitly prohibited, and unspecified extensions.
    """

    model_config = ConfigDict(extra="forbid")

    explicitly_permitted_extensions: list[str] = Field(default_factory=list)
    explicitly_prohibited_extensions: list[str] = Field(default_factory=list)
    prohibited_content_types: list[str] = Field(default_factory=list)
    software_dependent_source_allowed: bool = False
    unspecified_extensions_policy: RuleStatus = Field(default=RuleStatus.UNSPECIFIED)
    archive_required: bool = False
    archive_format: str | None = None
    notes: str
    deliverables: list[DeliverableRequirement] = Field(..., min_length=1)

    @field_validator("explicitly_permitted_extensions", "explicitly_prohibited_extensions")
    @classmethod
    def normalize_extension_lists(cls, value: list[str]) -> list[str]:
        return sorted({_normalize_extension(ext) for ext in value})

    @field_validator("archive_format")
    @classmethod
    def normalize_archive_format(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _normalize_extension(value)


class FileSpecificNamingRule(BaseModel):
    """Extension point for per-deliverable file naming constraints (future iterations)."""

    model_config = ConfigDict(extra="forbid")

    deliverable_id: str
    exact_pattern: str | None = None
    regex_pattern: str | None = None
    required_components: list[str] = Field(default_factory=list)
    case_sensitive: bool | None = None
    notes: str | None = None


class NamingConventionConfig(BaseModel):
    """
    Structured placeholder for future naming convention configurations.

    Left intentionally unconfigured (`configured=False`, `status='unspecified'`)
    until official naming conventions are supplied.
    """

    model_config = ConfigDict(extra="forbid")

    configured: bool = False
    status: RuleStatus = Field(default=RuleStatus.UNSPECIFIED)
    exact_patterns: list[str] = Field(default_factory=list)
    regex_patterns: list[str] = Field(default_factory=list)
    required_components: list[str] = Field(default_factory=list)
    case_sensitive: bool | None = None
    file_specific_rules: list[FileSpecificNamingRule] = Field(default_factory=list)
    notes: str = Field(
        default=(
            "Official file naming conventions have not yet been supplied. "
            "Schema extension point is ready; no naming rules have been invented."
        )
    )
    provenance: RuleProvenance | None = None


class ExternalAssetPolicy(BaseModel):
    """Summary of external asset rules, declaration obligations, and ambiguities."""

    model_config = ConfigDict(extra="forbid")

    status: RuleStatus
    summary: str
    allowed_assets: list[str] = Field(default_factory=list)
    prohibited_assets: list[str] = Field(default_factory=list)
    conditional_assets: list[str] = Field(default_factory=list)
    declaration_required: bool | None = None
    declaration_notes: str | None = None
    internet_inspiration_status: RuleStatus = RuleStatus.UNSPECIFIED
    ambiguity_flag: bool = False
    ambiguity_notes: str | None = None
    related_rule_ids: list[str] = Field(default_factory=list)


class AIPolicy(BaseModel):
    """Summary of AI-generation and generative fill prohibitions."""

    model_config = ConfigDict(extra="forbid")

    status: RuleStatus
    generative_fill_prohibited: bool
    summary: str
    related_rule_ids: list[str] = Field(default_factory=list)


class ScreenshotRequirements(BaseModel):
    """Structured screenshot cadence, validity windows, and submission channel."""

    model_config = ConfigDict(extra="forbid")

    required: bool
    cadence: str
    minimum_count: int | None = Field(default=None, ge=0)
    per_laptop_minimum: int | None = Field(default=None, ge=0)
    per_project_minimum: int | None = Field(default=None, ge=0)
    submission_channel: str | None = None
    capture_window_minutes: float | None = Field(default=None, gt=0)
    submission_window_minutes: float | None = Field(default=None, gt=0)
    delay_window_minutes: float | None = Field(default=None, gt=0)
    delay_penalty_points: float | None = Field(default=None, ge=0)
    daily_form_open_minutes: int | None = Field(default=None, gt=0)
    full_screen_required: bool | None = None
    timestamp_visible_required: bool | None = None
    ambiguity_flag: bool = False
    ambiguity_notes: str | None = None
    related_rule_ids: list[str] = Field(default_factory=list)


class PenaltyTier(BaseModel):
    """Single bracket or trigger inside a penalty schedule."""

    model_config = ConfigDict(extra="forbid")

    label: str
    min_value: float | None = None
    max_value: float | None = None
    min_inclusive: bool = True
    max_inclusive: bool = True
    points_deducted: float | None = None
    action: str = Field(
        ...,
        description="One of: point_deduction, submission_rejected, disqualification, progressive_continuation",
    )
    notes: str | None = None


class PenaltySchedule(BaseModel):
    """Structured representation of a rulebook penalty schedule."""

    model_config = ConfigDict(extra="forbid")

    penalty_id: str = Field(..., min_length=1)
    name: str
    category: str = Field(
        ...,
        description="late_submission, missing_screenshots, screenshot_delay, word_limit, disqualification_trigger",
    )
    unit: str
    status: RuleStatus
    progressive_continuation: bool = False
    continuation_formula_note: str | None = None
    tiers: list[PenaltyTier] = Field(..., min_length=1)
    ambiguity_flag: bool = False
    ambiguity_notes: str | None = None
    provenance: RuleProvenance


class JudgingCriterion(BaseModel):
    """Single weighted judging criterion from the official judging table."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., min_length=1)
    weight_percent: int = Field(..., ge=1, le=100)
    description: str | None = None
    provenance: RuleProvenance


class AmbiguityRecord(BaseModel):
    """Explicitly tracked contradiction, boundary overlap, or unclear wording in the PDF."""

    model_config = ConfigDict(extra="forbid")

    ambiguity_id: str = Field(..., min_length=1)
    competition_id: str = Field(..., min_length=1)
    competition_name: str = Field(..., min_length=1)
    title: str = Field(..., min_length=1)
    description: str = Field(..., min_length=1)
    status: RuleStatus = Field(default=RuleStatus.AMBIGUOUS)
    affected_rule_ids: list[str] = Field(default_factory=list)
    pages: list[int] = Field(..., min_length=1)
    original_excerpts: list[str] = Field(..., min_length=1)
    recommended_manual_review_action: str = Field(..., min_length=1)


class CompetitionConfig(BaseModel):
    """Complete canonical rules engine configuration for one Digital Arts Cup event."""

    model_config = ConfigDict(extra="forbid")

    competition_id: str = Field(..., min_length=1)
    display_name: str = Field(..., min_length=1)
    short_code: str = Field(..., min_length=2, max_length=6)
    category: str = Field(..., min_length=1)
    cup_points: int = Field(..., ge=1)
    description: str = Field(..., min_length=1)
    event_type: str = Field(..., min_length=1)
    event_mode: EventMode
    source: RulebookSource
    team_constraints: TeamConstraints
    timing: TimingConstraints
    project_categories: list[str] = Field(default_factory=list)
    file_formats: FileFormatPolicy
    naming_conventions: NamingConventionConfig = Field(
        default_factory=NamingConventionConfig
    )
    external_assets: ExternalAssetPolicy
    ai_policy: AIPolicy
    screenshot_requirements: ScreenshotRequirements
    penalties: list[PenaltySchedule] = Field(..., min_length=1)
    judging_criteria: list[JudgingCriterion] = Field(..., min_length=1)
    rules: list[CompetitionRule] = Field(..., min_length=1)
    ambiguities: list[AmbiguityRecord] = Field(default_factory=list)
