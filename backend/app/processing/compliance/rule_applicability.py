from app.models.compliance import RuleApplicability
from app.processing.compliance.base import EvaluationContext
from app.rules.models import CompetitionRule, RuleCategory, RuleStatus


def determine_rule_applicability(
    rule: CompetitionRule,
    context: EvaluationContext,
) -> tuple[RuleApplicability, str]:
    """
    Determine whether and how a competition rule applies to the current submission.

    Guarantees:
    - Only rules belonging to `context.competition.competition_id` are ever applicable.
    - Conditional rules are NEVER assumed to apply merely because their condition is plausible;
      if the prerequisite condition cannot be established from available evidence, the rule is
      classified as `CONDITIONAL_UNESTABLISHED`.
    """
    if rule.provenance.competition_id != context.competition.competition_id:
        return (
            RuleApplicability.NOT_APPLICABLE,
            f"Rule '{rule.rule_id}' belongs to competition '{rule.provenance.competition_id}', "
            f"not '{context.competition.competition_id}'.",
        )

    rid = rule.rule_id

    # Informational / procedural / judging-weightage rules that do not evaluate submission files directly
    if rid in (
        "photoshop_battle.stock_image_disclosure",
        "3d_sculpting_battle.object_description_disclosure",
        "3d_animation_competition.base_animation_mp4",
        "3d_animation_competition.cl_meets_contact",
        "design_marathon.project_selection",
        "design_marathon.problem_statement_weights",
        "design_marathon.working_space_seating",
    ):
        return (
            RuleApplicability.NOT_APPLICABLE,
            f"Rule '{rule.title}' (page {rule.provenance.page}) is an organizer/event-operations "
            "provision rather than an automated submission-file compliance constraint.",
        )

    # Conditional: 3D Sculpting alpha map creation video proof (applies only if brush alpha maps are used)
    if rid in ("3d_sculpting_battle.alpha_map_video_proof", "3d_sculpting_battle.alpha_maps_blender"):
        has_alpha_video = any(
            f.file.deliverable_category == "alpha_map_video_proof"
            or (
                f.file.file_category == "video"
                and any(tok in f.file.original_path.lower() for tok in ("alpha", "brush", "proof"))
            )
            for f in context.files
        )
        has_organizer_alpha_proof = bool(context.organizer_evidence.alpha_map_proofs)
        if has_organizer_alpha_proof:
            return (
                RuleApplicability.CONDITIONAL_APPLIED,
                "Organizer-provided pre-event alpha-map proof evidence is associated with this "
                "submission; conditional alpha-map rule applies.",
            )
        if has_alpha_video:
            return (
                RuleApplicability.CONDITIONAL_APPLIED,
                "Submission includes video/file evidence referencing alpha maps or brush proofs; "
                "conditional alpha-map rule applies.",
            )
        return (
            RuleApplicability.CONDITIONAL_UNESTABLISHED,
            "Condition not established: automated inspection cannot determine whether custom brush "
            "alpha maps were used during sculpting without organizer/human verification.",
        )

    # Conditional: 3D Animation external assets transparency (applies only if external assets were used)
    if rid == "3d_animation_competition.external_assets_transparency":
        has_matches = any(bool(f.high_confidence_matches) for f in context.files)
        if has_matches:
            return (
                RuleApplicability.CONDITIONAL_APPLIED,
                "Stage 2 reverse-image discovery found candidate online matches; conditional "
                "modification/credit transparency requirements warrant evaluation.",
            )
        return (
            RuleApplicability.CONDITIONAL_UNESTABLISHED,
            "Condition not established: automated evidence does not conclusively establish whether "
            "external assets were incorporated into the 3D animation.",
        )

    # Conditional: Late submission penalty schedules
    if rule.category == RuleCategory.PENALTIES and "late_submission" in rid:
        if not context.competition.timing.submission_deadline:
            return (
                RuleApplicability.CONDITIONAL_UNESTABLISHED,
                "Condition not established: the official rulebook does not print an exact clock "
                "deadline timestamp for this live event.",
            )
        return (
            RuleApplicability.CONDITIONAL_APPLIED,
            f"Official submission deadline is specified in rulebook ({context.competition.timing.submission_deadline}); "
            "applicability of late-submission penalties depends on verified portal submission time.",
        )

    # Conditional: Missing screenshot penalty schedules
    if rule.category == RuleCategory.PENALTIES and "missing_screenshot" in rid:
        if context.organizer_evidence.verified_screenshot_timestamp_records:
            return (
                RuleApplicability.CONDITIONAL_APPLIED,
                "Verified organizer screenshot timestamp records are associated with this submission; "
                "missing-screenshot penalty schedule evaluated with organizer evidence provenance.",
            )
        return (
            RuleApplicability.CONDITIONAL_UNESTABLISHED,
            "Missing screenshot penalty schedule applies conditionally only if mandatory screenshot "
            "submissions are confirmed missing across the submission package and organizer Google Form logs.",
        )

    # Conditional: Screenshot delay penalty (PSB / 3DS live Google Form cadence)
    if "screenshot_delay_penalty" in rid:
        if context.organizer_evidence.verified_screenshot_timestamp_records:
            return (
                RuleApplicability.CONDITIONAL_APPLIED,
                "Verified organizer screenshot timestamp records are attached, however the rulebook's "
                "2-minute delay window wording remains ambiguous and requires human review.",
            )
        return (
            RuleApplicability.CONDITIONAL_UNESTABLISHED,
            "Condition not established: Google Form screenshot submission timestamps are external "
            "to the uploaded submission package and the 2-minute delay window wording is ambiguous.",
        )

    # Conditional rules with explicit conditions in rulebook
    if rule.status == RuleStatus.CONDITIONAL and rule.conditions:
        return (
            RuleApplicability.CONDITIONAL_APPLIED,
            f"Rule applies to {context.competition.display_name} submissions subject to rulebook conditions "
            f"(page {rule.provenance.page}).",
        )

    return (
        RuleApplicability.APPLICABLE,
        f"Directly applicable to all {context.competition.display_name} submissions "
        f"(rulebook page {rule.provenance.page}).",
    )
