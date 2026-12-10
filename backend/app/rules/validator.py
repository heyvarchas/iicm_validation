from app.rules.models import CompetitionConfig, RuleStatus
from app.rules.provenance import RuleProvenance


class CompetitionValidationError(ValueError):
    """Raised when a competition configuration fails semantic validation."""

    def __init__(self, competition_id: str, errors: list[str]) -> None:
        self.competition_id = competition_id
        self.errors = errors
        joined = "; ".join(errors)
        super().__init__(f"Validation failed for '{competition_id}': {joined}")


def _validate_provenance(
    provenance: RuleProvenance,
    competition_id: str,
    allowed_pages: set[int],
    context: str,
    errors: list[str],
) -> None:
    if provenance.competition_id != competition_id:
        errors.append(
            f"{context}: provenance.competition_id '{provenance.competition_id}' "
            f"does not match '{competition_id}'"
        )
    if provenance.page not in allowed_pages:
        errors.append(
            f"{context}: provenance.page {provenance.page} is not in competition "
            f"source pages {sorted(allowed_pages)}"
        )


def validate_competition_config(config: CompetitionConfig) -> list[str]:
    """
    Perform cross-field and semantic integrity checks on a parsed CompetitionConfig.

    Returns a list of error strings (empty when completely valid).
    """
    errors: list[str] = []
    comp_id = config.competition_id
    allowed_pages = set(config.source.pages)

    # 1. Validate unique rule IDs, naming convention, and provenance
    seen_rule_ids: set[str] = set()
    prefix = f"{comp_id}."
    for rule in config.rules:
        if rule.rule_id in seen_rule_ids:
            errors.append(f"Duplicate rule_id '{rule.rule_id}' in competition '{comp_id}'")
        seen_rule_ids.add(rule.rule_id)

        if not rule.rule_id.startswith(prefix):
            errors.append(
                f"Rule '{rule.rule_id}' must use canonical prefix '{prefix}'"
            )

        _validate_provenance(
            rule.provenance, comp_id, allowed_pages, f"rule '{rule.rule_id}'", errors
        )

        if rule.ambiguity_flag and not rule.ambiguity_reason:
            errors.append(
                f"Rule '{rule.rule_id}' has ambiguity_flag=True without ambiguity_reason"
            )

        if rule.status == RuleStatus.CONDITIONAL and not rule.conditions:
            errors.append(
                f"Rule '{rule.rule_id}' has status='conditional' but defines no conditions"
            )

    # 2. Validate cross-references to rule IDs
    for rule in config.rules:
        for conflict_id in rule.conflicting_rule_ids:
            if conflict_id not in seen_rule_ids:
                errors.append(
                    f"Rule '{rule.rule_id}' references unknown conflicting_rule_id '{conflict_id}'"
                )

    for rel_id in config.external_assets.related_rule_ids:
        if rel_id not in seen_rule_ids:
            errors.append(
                f"external_assets references unknown rule_id '{rel_id}'"
            )

    for rel_id in config.ai_policy.related_rule_ids:
        if rel_id not in seen_rule_ids:
            errors.append(f"ai_policy references unknown rule_id '{rel_id}'")

    for rel_id in config.screenshot_requirements.related_rule_ids:
        if rel_id not in seen_rule_ids:
            errors.append(
                f"screenshot_requirements references unknown rule_id '{rel_id}'"
            )

    # 3. Validate provenance on structured sections
    _validate_provenance(
        config.team_constraints.provenance,
        comp_id,
        allowed_pages,
        "team_constraints",
        errors,
    )
    _validate_provenance(
        config.timing.provenance, comp_id, allowed_pages, "timing", errors
    )

    seen_deliverables: set[str] = set()
    for deliverable in config.file_formats.deliverables:
        if deliverable.deliverable_id in seen_deliverables:
            errors.append(
                f"Duplicate deliverable_id '{deliverable.deliverable_id}' in '{comp_id}'"
            )
        seen_deliverables.add(deliverable.deliverable_id)
        _validate_provenance(
            deliverable.provenance,
            comp_id,
            allowed_pages,
            f"deliverable '{deliverable.deliverable_id}'",
            errors,
        )

    seen_penalties: set[str] = set()
    for penalty in config.penalties:
        if penalty.penalty_id in seen_penalties:
            errors.append(
                f"Duplicate penalty_id '{penalty.penalty_id}' in '{comp_id}'"
            )
        seen_penalties.add(penalty.penalty_id)
        _validate_provenance(
            penalty.provenance,
            comp_id,
            allowed_pages,
            f"penalty '{penalty.penalty_id}'",
            errors,
        )

    # 4. Validate judging criteria sum to 100%
    total_weight = sum(criterion.weight_percent for criterion in config.judging_criteria)
    if total_weight != 100:
        errors.append(
            f"Judging criteria weights must sum to 100%, got {total_weight}%"
        )
    for criterion in config.judging_criteria:
        _validate_provenance(
            criterion.provenance,
            comp_id,
            allowed_pages,
            f"judging criterion '{criterion.name}'",
            errors,
        )

    # 5. Validate file extension policies
    permitted = set(config.file_formats.explicitly_permitted_extensions)
    prohibited = set(config.file_formats.explicitly_prohibited_extensions)
    overlap = permitted & prohibited
    if overlap:
        errors.append(
            f"Extensions cannot be both permitted and prohibited: {sorted(overlap)}"
        )

    if config.file_formats.unspecified_extensions_policy == RuleStatus.ALLOWED:
        errors.append(
            "unspecified_extensions_policy must never be 'allowed'; "
            "unspecified extensions must remain 'unspecified' or require review"
        )

    # 6. Validate naming convention placeholder integrity
    if (
        not config.naming_conventions.configured
        and config.naming_conventions.status == RuleStatus.ALLOWED
    ):
        errors.append(
            "Unconfigured naming_conventions must not have status='allowed'"
        )

    # 7. Validate ambiguities
    seen_ambiguities: set[str] = set()
    for amb in config.ambiguities:
        if amb.ambiguity_id in seen_ambiguities:
            errors.append(
                f"Duplicate ambiguity_id '{amb.ambiguity_id}' in '{comp_id}'"
            )
        seen_ambiguities.add(amb.ambiguity_id)

        if amb.competition_id != comp_id:
            errors.append(
                f"Ambiguity '{amb.ambiguity_id}' has mismatched competition_id '{amb.competition_id}'"
            )
        for affected_id in amb.affected_rule_ids:
            if affected_id not in seen_rule_ids:
                errors.append(
                    f"Ambiguity '{amb.ambiguity_id}' references unknown rule_id '{affected_id}'"
                )
        for page in amb.pages:
            if page not in allowed_pages:
                errors.append(
                    f"Ambiguity '{amb.ambiguity_id}' references page {page} outside {sorted(allowed_pages)}"
                )

    return errors
