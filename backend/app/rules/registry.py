from functools import lru_cache
from pathlib import Path

from app.core.exceptions import (
    CompetitionNotFoundError,
    RuleNotFoundError,
    RulesEngineError,
)
from app.rules.loader import EXPECTED_COMPETITION_ORDER, load_all_competitions
from app.rules.models import (
    CompetitionConfig,
    CompetitionRule,
    ExtensionPolicyStatus,
    RuleCategory,
    RuleStatus,
)
from app.rules.provenance import (
    RULEBOOK_RELATIVE_PATH,
    RULEBOOK_TITLE,
    resolve_rulebook_pdf_path,
)
from app.rules.schemas import (
    AmbiguitiesResponse,
    CompetitionHealthItem,
    CompetitionJudgingCriteriaResponse,
    CompetitionListResponse,
    CompetitionPenaltiesResponse,
    CompetitionRequirementsResponse,
    CompetitionRuleResponse,
    CompetitionRulesResponse,
    CompetitionSummary,
    ExtensionEvaluation,
    RulesHealthResponse,
)
from app.rules.validator import validate_competition_config


class RulesRegistry:
    """
    Single source of truth for all Inter IIT Cultural Meet 9.0 Digital Arts Cup rules.

    Future pipeline stages (format validation, naming compliance, reverse-image lookup,
    AI detection, and report generation) must query this registry rather than
    hardcoding competition-specific conditionals.
    """

    def __init__(self, competitions_dir: Path | None = None) -> None:
        self._competitions_dir = competitions_dir
        self._competitions: dict[str, CompetitionConfig] = {}
        self._rules_index: dict[str, dict[str, CompetitionRule]] = {}
        self._load_errors: dict[str, list[str]] = {}
        self.reload()

    def reload(self) -> None:
        """Reload and validate all competition YAML files from disk."""
        loaded, errors = load_all_competitions(self._competitions_dir)
        self._competitions = loaded
        self._load_errors = errors
        self._rules_index = {
            comp_id: {rule.rule_id: rule for rule in config.rules}
            for comp_id, config in loaded.items()
        }

    @property
    def is_healthy(self) -> bool:
        expected_present = all(
            comp_id in self._competitions for comp_id in EXPECTED_COMPETITION_ORDER
        )
        return expected_present and not self._load_errors

    def list_competitions(self) -> CompetitionListResponse:
        summaries = [
            CompetitionSummary(
                competition_id=cfg.competition_id,
                display_name=cfg.display_name,
                short_code=cfg.short_code,
                category=cfg.category,
                cup_points=cfg.cup_points,
                event_type=cfg.event_type,
                event_mode=cfg.event_mode,
                description=cfg.description,
                teams_per_iit=cfg.team_constraints.teams_per_iit_display,
                participants_per_team=cfg.team_constraints.participants_display,
                duration=cfg.timing.duration_display,
                submission_deadline=cfg.timing.submission_deadline,
                rule_count=len(cfg.rules),
                ambiguity_count=len(cfg.ambiguities),
                rulebook_pages=cfg.source.pages,
            )
            for cfg in self._competitions.values()
        ]
        return CompetitionListResponse(
            rulebook_title=RULEBOOK_TITLE,
            total=len(summaries),
            competitions=summaries,
        )

    def get_competition(self, competition_id: str) -> CompetitionConfig:
        config = self._competitions.get(competition_id)
        if config is None:
            raise CompetitionNotFoundError(competition_id)
        return config

    def get_requirements(self, competition_id: str) -> CompetitionRequirementsResponse:
        cfg = self.get_competition(competition_id)
        return CompetitionRequirementsResponse(
            competition_id=cfg.competition_id,
            display_name=cfg.display_name,
            source=cfg.source,
            team_constraints=cfg.team_constraints,
            timing=cfg.timing,
            file_formats=cfg.file_formats,
            naming_conventions=cfg.naming_conventions,
            external_assets=cfg.external_assets,
            ai_policy=cfg.ai_policy,
            screenshot_requirements=cfg.screenshot_requirements,
            project_categories=cfg.project_categories,
        )

    def get_rules(
        self,
        competition_id: str,
        *,
        category: RuleCategory | None = None,
        status: RuleStatus | None = None,
    ) -> CompetitionRulesResponse:
        cfg = self.get_competition(competition_id)
        rules = cfg.rules
        if category is not None:
            rules = [r for r in rules if r.category == category]
        if status is not None:
            rules = [r for r in rules if r.status == status]
        return CompetitionRulesResponse(
            competition_id=cfg.competition_id,
            display_name=cfg.display_name,
            source=cfg.source,
            total=len(rules),
            rules=rules,
        )

    def get_rule(self, competition_id: str, rule_id: str) -> CompetitionRuleResponse:
        cfg = self.get_competition(competition_id)
        rule = self._rules_index[cfg.competition_id].get(rule_id)
        if rule is None:
            raise RuleNotFoundError(competition_id, rule_id)
        return CompetitionRuleResponse(
            competition_id=cfg.competition_id,
            display_name=cfg.display_name,
            rule=rule,
        )

    def get_penalties(self, competition_id: str) -> CompetitionPenaltiesResponse:
        cfg = self.get_competition(competition_id)
        return CompetitionPenaltiesResponse(
            competition_id=cfg.competition_id,
            display_name=cfg.display_name,
            source=cfg.source,
            total=len(cfg.penalties),
            penalties=cfg.penalties,
        )

    def get_judging_criteria(
        self, competition_id: str
    ) -> CompetitionJudgingCriteriaResponse:
        cfg = self.get_competition(competition_id)
        total_weight = sum(item.weight_percent for item in cfg.judging_criteria)
        return CompetitionJudgingCriteriaResponse(
            competition_id=cfg.competition_id,
            display_name=cfg.display_name,
            source=cfg.source,
            total_weight_percent=total_weight,
            criteria=cfg.judging_criteria,
        )

    def list_ambiguities(
        self, competition_id: str | None = None
    ) -> AmbiguitiesResponse:
        if competition_id is not None:
            cfg = self.get_competition(competition_id)
            configs = [cfg]
        else:
            configs = list(self._competitions.values())

        ambiguities = []
        by_competition: dict[str, int] = {}
        for cfg in configs:
            by_competition[cfg.competition_id] = len(cfg.ambiguities)
            ambiguities.extend(cfg.ambiguities)

        return AmbiguitiesResponse(
            total=len(ambiguities),
            by_competition=by_competition,
            ambiguities=ambiguities,
        )

    def evaluate_file_extension(
        self, competition_id: str, extension: str
    ) -> ExtensionEvaluation:
        """
        Determine whether an extension is explicitly permitted, explicitly prohibited,
        or unspecified for a competition.

        Crucially, extensions not explicitly mentioned in the rulebook return
        `ExtensionPolicyStatus.UNSPECIFIED` (never `EXPLICITLY_PERMITTED`).
        """
        cfg = self.get_competition(competition_id)
        normalized = extension.strip().lower()
        if not normalized.startswith("."):
            normalized = f".{normalized}"

        policy = cfg.file_formats

        if normalized in policy.explicitly_prohibited_extensions:
            return ExtensionEvaluation(
                competition_id=cfg.competition_id,
                extension=normalized,
                policy_status=ExtensionPolicyStatus.EXPLICITLY_PROHIBITED,
                rule_status=RuleStatus.PROHIBITED,
                software_dependent_source_allowed=policy.software_dependent_source_allowed,
                reason=f"Extension '{normalized}' is explicitly prohibited for {cfg.display_name}.",
            )

        if normalized in policy.explicitly_permitted_extensions:
            return ExtensionEvaluation(
                competition_id=cfg.competition_id,
                extension=normalized,
                policy_status=ExtensionPolicyStatus.EXPLICITLY_PERMITTED,
                rule_status=RuleStatus.ALLOWED,
                software_dependent_source_allowed=policy.software_dependent_source_allowed,
                reason=f"Extension '{normalized}' is explicitly permitted by the official rulebook for {cfg.display_name}.",
            )

        software_note = (
            " Note: the rulebook permits the native source file of whichever software was used, "
            "which must be verified against deliverable context rather than assumed globally permitted."
            if policy.software_dependent_source_allowed
            else ""
        )
        return ExtensionEvaluation(
            competition_id=cfg.competition_id,
            extension=normalized,
            policy_status=ExtensionPolicyStatus.UNSPECIFIED,
            rule_status=policy.unspecified_extensions_policy,
            software_dependent_source_allowed=policy.software_dependent_source_allowed,
            reason=(
                f"Extension '{normalized}' is not explicitly specified in the official rulebook "
                f"for {cfg.display_name} and is therefore treated as unspecified (not automatically permitted)."
                f"{software_note}"
            ),
        )

    def health_check(self) -> RulesHealthResponse:
        items: list[CompetitionHealthItem] = []
        top_errors: list[str] = []

        for source_key, source_errors in self._load_errors.items():
            for err in source_errors:
                top_errors.append(f"{source_key}: {err}")

        all_ids = list(EXPECTED_COMPETITION_ORDER) + [
            cid for cid in self._competitions if cid not in EXPECTED_COMPETITION_ORDER
        ]

        total_rules = 0
        total_ambiguities = 0

        for comp_id in all_ids:
            cfg = self._competitions.get(comp_id)
            if cfg is None:
                missing_errors = self._load_errors.get(
                    comp_id, [f"Competition configuration '{comp_id}' is missing"]
                )
                items.append(
                    CompetitionHealthItem(
                        competition_id=comp_id,
                        display_name=comp_id,
                        loaded=False,
                        valid=False,
                        rule_count=0,
                        ambiguity_count=0,
                        judging_weight_sum=0,
                        errors=missing_errors,
                    )
                )
                top_errors.append(f"Missing expected competition '{comp_id}'")
                continue

            validation_errors = validate_competition_config(cfg)
            weight_sum = sum(c.weight_percent for c in cfg.judging_criteria)
            total_rules += len(cfg.rules)
            total_ambiguities += len(cfg.ambiguities)
            if validation_errors:
                top_errors.extend(
                    f"{comp_id}: {err}" for err in validation_errors
                )

            items.append(
                CompetitionHealthItem(
                    competition_id=cfg.competition_id,
                    display_name=cfg.display_name,
                    loaded=True,
                    valid=len(validation_errors) == 0,
                    rule_count=len(cfg.rules),
                    ambiguity_count=len(cfg.ambiguities),
                    judging_weight_sum=weight_sum,
                    errors=validation_errors,
                )
            )

        status = "healthy" if not top_errors else "unhealthy"
        pdf_path = resolve_rulebook_pdf_path()

        return RulesHealthResponse(
            status=status,
            rulebook_source_present=pdf_path is not None,
            rulebook_source_path=RULEBOOK_RELATIVE_PATH,
            expected_competitions=len(EXPECTED_COMPETITION_ORDER),
            loaded_competitions=len(self._competitions),
            total_rules=total_rules,
            total_ambiguities=total_ambiguities,
            competitions=items,
            errors=top_errors,
        )

    def ensure_healthy(self) -> None:
        report = self.health_check()
        if report.status != "healthy":
            raise RulesEngineError(
                "Competition rules engine failed startup validation.",
                details=report.errors,
            )


@lru_cache(maxsize=1)
def get_rules_registry() -> RulesRegistry:
    """Return the singleton centralized rules registry."""
    return RulesRegistry()
