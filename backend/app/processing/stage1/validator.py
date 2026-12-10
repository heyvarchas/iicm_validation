from dataclasses import dataclass, field

from app.models.submission import DetectionStatus, FileProcessingOutcome
from app.processing.classification.deliverable_classifier import (
    DeliverableClassification,
    DeliverableClassifier,
)
from app.processing.conversion.registry import ConverterRegistry
from app.processing.inspection.file_inspector import InspectedFile
from app.processing.inspection.format_signatures import format_for_extension, get_format_info
from app.rules.models import ExtensionPolicyStatus, RuleStatus
from app.rules.registry import RulesRegistry


@dataclass
class ValidationDecision:
    classification: DeliverableClassification
    rule_policy_status: str
    required_format_display: str
    primary_outcome: FileProcessingOutcome
    outcome_tags: list[str] = field(default_factory=list)
    should_convert: bool = False
    target_format: str | None = None
    target_extension: str | None = None
    copy_unchanged_to_stage1: bool = True
    action_summary: str = ""
    reason: str = ""
    provenance_rule_number: str | None = None
    provenance_page: int | None = None


class Stage1FormatValidator:
    """
    Evaluates each inspected file strictly against the centralized RulesRegistry
    from Itch 2. Never invents competition rules or arbitrarily converts files
    whose required format is unspecified.
    """

    def __init__(
        self,
        rules_registry: RulesRegistry,
        converter_registry: ConverterRegistry,
        classifier: DeliverableClassifier | None = None,
    ) -> None:
        self.rules_registry = rules_registry
        self.converter_registry = converter_registry
        self.classifier = classifier or DeliverableClassifier()

    def evaluate(
        self,
        competition_id: str,
        inspected: InspectedFile,
    ) -> ValidationDecision:
        config = self.rules_registry.get_competition(competition_id)
        classification = self.classifier.classify(config, inspected)
        deliverable = classification.deliverable

        # Query centralized RulesRegistry for extension evaluation
        ext_for_eval = inspected.original_extension or (inspected.detected_extension or ".unknown")
        ext_eval = self.rules_registry.evaluate_file_extension(competition_id, ext_for_eval)
        policy_status = ext_eval.policy_status

        prov_rule = deliverable.provenance.rule_number if deliverable else None
        prov_page = deliverable.provenance.page if deliverable else None

        required_display = self._format_required_display(deliverable)

        # 1. Corrupted or unreadable file -> never convert, flag manual review, omit from clean output
        if inspected.detection_status == DetectionStatus.CORRUPTED:
            return ValidationDecision(
                classification=classification,
                rule_policy_status=policy_status.value,
                required_format_display=required_display,
                primary_outcome=FileProcessingOutcome.MANUAL_REVIEW_REQUIRED,
                outcome_tags=[FileProcessingOutcome.MANUAL_REVIEW_REQUIRED.value],
                should_convert=False,
                copy_unchanged_to_stage1=False,
                action_summary="Flagged corrupted — excluded from clean output",
                reason=inspected.corrupted_reason
                or f"File '{inspected.filename}' failed structural integrity validation.",
                provenance_rule_number=prov_rule,
                provenance_page=prov_page,
            )

        # 2. Explicitly prohibited extension (either globally or on deliverable)
        if policy_status == ExtensionPolicyStatus.EXPLICITLY_PROHIBITED or (
            deliverable
            and inspected.original_extension in deliverable.prohibited_extensions
        ):
            return ValidationDecision(
                classification=classification,
                rule_policy_status=ExtensionPolicyStatus.EXPLICITLY_PROHIBITED.value,
                required_format_display=required_display,
                primary_outcome=FileProcessingOutcome.EXPLICITLY_PROHIBITED,
                outcome_tags=[
                    FileProcessingOutcome.EXPLICITLY_PROHIBITED.value,
                    FileProcessingOutcome.MANUAL_REVIEW_REQUIRED.value,
                ],
                should_convert=False,
                copy_unchanged_to_stage1=False,
                action_summary="Rejected — explicitly prohibited extension",
                reason=ext_eval.reason,
                provenance_rule_number=prov_rule,
                provenance_page=prov_page,
            )

        # 3. Unknown binary format -> never convert, mark UNSPECIFIED / MANUAL_REVIEW_REQUIRED
        if inspected.detection_status == DetectionStatus.UNKNOWN_FORMAT:
            return ValidationDecision(
                classification=classification,
                rule_policy_status=policy_status.value,
                required_format_display=required_display,
                primary_outcome=FileProcessingOutcome.MANUAL_REVIEW_REQUIRED,
                outcome_tags=[
                    FileProcessingOutcome.UNSPECIFIED.value,
                    FileProcessingOutcome.MANUAL_REVIEW_REQUIRED.value,
                ],
                should_convert=False,
                copy_unchanged_to_stage1=True,
                action_summary="Preserved unchanged — unknown format, manual review required",
                reason=(
                    f"Actual file format of '{inspected.filename}' could not be identified "
                    f"(MIME: {inspected.mime_type}). {ext_eval.reason}"
                ),
                provenance_rule_number=prov_rule,
                provenance_page=prov_page,
            )

        # 4. Archive container retained in inventory (e.g. nested ZIP under keep_as_file or RAR/7Z)
        if inspected.detection_status == DetectionStatus.ARCHIVE_CONTAINER:
            if policy_status == ExtensionPolicyStatus.EXPLICITLY_PERMITTED:
                return ValidationDecision(
                    classification=classification,
                    rule_policy_status=policy_status.value,
                    required_format_display=required_display,
                    primary_outcome=FileProcessingOutcome.EXPLICITLY_PERMITTED,
                    outcome_tags=[
                        FileProcessingOutcome.EXPLICITLY_PERMITTED.value,
                        FileProcessingOutcome.UNCHANGED.value,
                    ],
                    should_convert=False,
                    copy_unchanged_to_stage1=True,
                    action_summary="Preserved unchanged — permitted archive container",
                    reason=ext_eval.reason,
                    provenance_rule_number=prov_rule,
                    provenance_page=prov_page,
                )
            return ValidationDecision(
                classification=classification,
                rule_policy_status=policy_status.value,
                required_format_display=required_display,
                primary_outcome=FileProcessingOutcome.MANUAL_REVIEW_REQUIRED,
                outcome_tags=[
                    FileProcessingOutcome.UNSPECIFIED.value,
                    FileProcessingOutcome.MANUAL_REVIEW_REQUIRED.value,
                ],
                should_convert=False,
                copy_unchanged_to_stage1=True,
                action_summary="Preserved unchanged — archive container requires manual review",
                reason=(
                    f"Archive container '{inspected.filename}' ({inspected.detected_format.upper()}) "
                    f"is not explicitly permitted for {config.display_name}. {ext_eval.reason}"
                ),
                provenance_rule_number=prov_rule,
                provenance_page=prov_page,
            )

        # 5. Extension vs actual signature MISMATCH
        if inspected.detection_status == DetectionStatus.EXTENSION_MISMATCH:
            return self._evaluate_mismatch(
                config_name=config.display_name,
                inspected=inspected,
                classification=classification,
                policy_status=policy_status,
                required_display=required_display,
                prov_rule=prov_rule,
                prov_page=prov_page,
            )

        # 6. Extension matches actual format -> evaluate against deliverable & rulebook
        if deliverable is None:
            # Deliverable could not be confidently classified; do not convert arbitrarily!
            if policy_status == ExtensionPolicyStatus.EXPLICITLY_PERMITTED:
                return ValidationDecision(
                    classification=classification,
                    rule_policy_status=policy_status.value,
                    required_format_display=required_display,
                    primary_outcome=FileProcessingOutcome.EXPLICITLY_PERMITTED,
                    outcome_tags=[
                        FileProcessingOutcome.EXPLICITLY_PERMITTED.value,
                        FileProcessingOutcome.UNCHANGED.value,
                    ],
                    should_convert=False,
                    copy_unchanged_to_stage1=True,
                    action_summary="Preserved unchanged — explicitly permitted extension",
                    reason=(
                        f"{ext_eval.reason} Deliverable role was not uniquely identified, "
                        "so file is preserved unchanged."
                    ),
                )
            return ValidationDecision(
                classification=classification,
                rule_policy_status=policy_status.value,
                required_format_display="Unspecified (unclassified deliverable)",
                primary_outcome=FileProcessingOutcome.UNSPECIFIED,
                outcome_tags=[
                    FileProcessingOutcome.UNSPECIFIED.value,
                    FileProcessingOutcome.MANUAL_REVIEW_REQUIRED.value,
                ],
                should_convert=False,
                copy_unchanged_to_stage1=True,
                action_summary="Preserved unchanged — UNSPECIFIED — MANUAL REVIEW REQUIRED",
                reason=(
                    f"UNSPECIFIED — MANUAL REVIEW REQUIRED: {classification.rationale} {ext_eval.reason}"
                ),
            )

        # 6a. Deliverable explicitly specifies permitted extensions (ALLOWED)
        if deliverable.extension_status == RuleStatus.ALLOWED and deliverable.permitted_extensions:
            if inspected.original_extension in deliverable.permitted_extensions:
                return ValidationDecision(
                    classification=classification,
                    rule_policy_status=ExtensionPolicyStatus.EXPLICITLY_PERMITTED.value,
                    required_format_display=required_display,
                    primary_outcome=FileProcessingOutcome.EXPLICITLY_PERMITTED,
                    outcome_tags=[
                        FileProcessingOutcome.EXPLICITLY_PERMITTED.value,
                        FileProcessingOutcome.UNCHANGED.value,
                    ],
                    should_convert=False,
                    copy_unchanged_to_stage1=True,
                    action_summary="Preserved unchanged — already compliant",
                    reason=(
                        f"File matches deliverable '{deliverable.name}' with explicitly permitted "
                        f"extension '{inspected.original_extension}' and verified {inspected.detected_format.upper()} signature."
                    ),
                    provenance_rule_number=prov_rule,
                    provenance_page=prov_page,
                )

            # Determine target conversion format from deliverable's permitted_extensions
            target_ext = deliverable.permitted_extensions[0]
            target_fmt = format_for_extension(target_ext)

            # Check if actual detected format is already the same underlying binary format
            # (e.g., '.jpg' when rulebook explicitly names '.jpeg'): do NOT fake-convert by rename!
            if target_fmt and inspected.detected_format == target_fmt:
                return ValidationDecision(
                    classification=classification,
                    rule_policy_status=policy_status.value,
                    required_format_display=required_display,
                    primary_outcome=FileProcessingOutcome.MANUAL_REVIEW_REQUIRED,
                    outcome_tags=[
                        FileProcessingOutcome.UNSPECIFIED.value,
                        FileProcessingOutcome.MANUAL_REVIEW_REQUIRED.value,
                    ],
                    should_convert=False,
                    copy_unchanged_to_stage1=True,
                    action_summary="Preserved unchanged — extension variant requires manual review",
                    reason=(
                        f"File is verified {inspected.detected_format.upper()} data with extension "
                        f"'{inspected.original_extension}', whereas deliverable '{deliverable.name}' "
                        f"explicitly specifies '{target_ext}'. Preserved unchanged without silent renaming."
                    ),
                    provenance_rule_number=prov_rule,
                    provenance_page=prov_page,
                )

            # Check if genuine conversion is safely supported
            if target_fmt and self.converter_registry.can_convert(
                inspected.detected_format, target_fmt
            ):
                return ValidationDecision(
                    classification=classification,
                    rule_policy_status=policy_status.value,
                    required_format_display=required_display,
                    primary_outcome=FileProcessingOutcome.CONVERSION_REQUIRED,
                    outcome_tags=[FileProcessingOutcome.CONVERSION_REQUIRED.value],
                    should_convert=True,
                    target_format=target_fmt,
                    target_extension=target_ext,
                    copy_unchanged_to_stage1=False,
                    action_summary=f"Convert {inspected.detected_format.upper()} -> {target_fmt.upper()} ({target_ext})",
                    reason=(
                        f"Deliverable '{deliverable.name}' explicitly requires {required_display}. "
                        f"Detected {inspected.detected_format.upper()} can be safely converted to {target_fmt.upper()}."
                    ),
                    provenance_rule_number=prov_rule,
                    provenance_page=prov_page,
                )

            # Explicit requirement exists, but safe automatic conversion is not possible
            return ValidationDecision(
                classification=classification,
                rule_policy_status=policy_status.value,
                required_format_display=required_display,
                primary_outcome=FileProcessingOutcome.MANUAL_REVIEW_REQUIRED,
                outcome_tags=[
                    FileProcessingOutcome.UNSPECIFIED.value,
                    FileProcessingOutcome.MANUAL_REVIEW_REQUIRED.value,
                ],
                should_convert=False,
                copy_unchanged_to_stage1=True,
                action_summary="Preserved unchanged — no safe automatic conversion available",
                reason=(
                    f"Deliverable '{deliverable.name}' requires {required_display}, but "
                    f"'{inspected.detected_format.upper()}' cannot be safely converted automatically. "
                    "Flagged for manual review."
                ),
                provenance_rule_number=prov_rule,
                provenance_page=prov_page,
            )

        # 6b. Conditional source deliverable (e.g. original_software_file: .psd, .ai, or native software used)
        if deliverable.extension_status == RuleStatus.CONDITIONAL:
            if inspected.original_extension in deliverable.permitted_extensions:
                return ValidationDecision(
                    classification=classification,
                    rule_policy_status=ExtensionPolicyStatus.EXPLICITLY_PERMITTED.value,
                    required_format_display=required_display,
                    primary_outcome=FileProcessingOutcome.EXPLICITLY_PERMITTED,
                    outcome_tags=[
                        FileProcessingOutcome.EXPLICITLY_PERMITTED.value,
                        FileProcessingOutcome.UNCHANGED.value,
                    ],
                    should_convert=False,
                    copy_unchanged_to_stage1=True,
                    action_summary="Preserved unchanged — explicitly permitted source file",
                    reason=(
                        f"Native source file '{inspected.filename}' matches explicitly listed "
                        f"extension '{inspected.original_extension}' for '{deliverable.name}'."
                    ),
                    provenance_rule_number=prov_rule,
                    provenance_page=prov_page,
                )
            return ValidationDecision(
                classification=classification,
                rule_policy_status=ExtensionPolicyStatus.UNSPECIFIED.value,
                required_format_display=required_display,
                primary_outcome=FileProcessingOutcome.MANUAL_REVIEW_REQUIRED,
                outcome_tags=[
                    FileProcessingOutcome.UNSPECIFIED.value,
                    FileProcessingOutcome.MANUAL_REVIEW_REQUIRED.value,
                ],
                should_convert=False,
                copy_unchanged_to_stage1=True,
                action_summary="Preserved unchanged — conditional native software file, manual review required",
                reason=(
                    f"Deliverable '{deliverable.name}' allows the native file of whichever software was used "
                    f"({deliverable.extension_notes or 'software-dependent'}). Extension '{inspected.original_extension}' "
                    "is not explicitly enumerated; preserved unchanged for manual verification."
                ),
                provenance_rule_number=prov_rule,
                provenance_page=prov_page,
            )

        # 6c. Unspecified deliverable extension (CRITICAL RULE: never arbitrarily convert!)
        return ValidationDecision(
            classification=classification,
            rule_policy_status=ExtensionPolicyStatus.UNSPECIFIED.value,
            required_format_display="Unspecified (Manual Review Required)",
            primary_outcome=FileProcessingOutcome.UNSPECIFIED,
            outcome_tags=[
                FileProcessingOutcome.UNSPECIFIED.value,
                FileProcessingOutcome.MANUAL_REVIEW_REQUIRED.value,
            ],
            should_convert=False,
            copy_unchanged_to_stage1=True,
            action_summary="Preserved unchanged — UNSPECIFIED — MANUAL REVIEW REQUIRED",
            reason=(
                f"UNSPECIFIED — MANUAL REVIEW REQUIRED: Rulebook does not specify a required file "
                f"extension for deliverable '{deliverable.name}' "
                f"({deliverable.extension_notes or 'extension unspecified'}). "
                "File preserved unchanged without automatic conversion."
            ),
            provenance_rule_number=prov_rule,
            provenance_page=prov_page,
        )

    def _evaluate_mismatch(
        self,
        *,
        config_name: str,
        inspected: InspectedFile,
        classification: DeliverableClassification,
        policy_status: ExtensionPolicyStatus,
        required_display: str,
        prov_rule: str | None,
        prov_page: int | None,
    ) -> ValidationDecision:
        """
        Handle files whose extension disagrees with their actual detected format signature.
        Never silently rename a file and claim conversion.
        """
        deliverable = classification.deliverable
        detected_info = get_format_info(inspected.detected_format)
        detected_ext = detected_info.canonical_extension if detected_info else inspected.detected_format

        mismatch_note = (
            f"Extension mismatch: '{inspected.filename}' has extension '{inspected.original_extension or '(none)'}', "
            f"but file signature identifies actual format as {inspected.detected_format.upper()} "
            f"({inspected.mime_type}, canonical extension {detected_ext})."
        )

        # Check if deliverable establishes an explicit target format different from actual format
        if (
            deliverable is not None
            and deliverable.extension_status == RuleStatus.ALLOWED
            and deliverable.permitted_extensions
        ):
            target_ext = deliverable.permitted_extensions[0]
            target_fmt = format_for_extension(target_ext)

            if target_fmt and target_fmt != inspected.detected_format:
                if self.converter_registry.can_convert(inspected.detected_format, target_fmt):
                    return ValidationDecision(
                        classification=classification,
                        rule_policy_status=policy_status.value,
                        required_format_display=required_display,
                        primary_outcome=FileProcessingOutcome.CONVERSION_REQUIRED,
                        outcome_tags=[
                            FileProcessingOutcome.ACTUAL_FORMAT_MISMATCH.value,
                            FileProcessingOutcome.CONVERSION_REQUIRED.value,
                        ],
                        should_convert=True,
                        target_format=target_fmt,
                        target_extension=target_ext,
                        copy_unchanged_to_stage1=False,
                        action_summary=(
                            f"Mismatch recorded; convert actual {inspected.detected_format.upper()} -> {target_fmt.upper()}"
                        ),
                        reason=(
                            f"{mismatch_note} Deliverable '{deliverable.name}' explicitly requires "
                            f"{required_display}; performing genuine conversion from actual "
                            f"{inspected.detected_format.upper()} data to {target_fmt.upper()} while preserving original."
                        ),
                        provenance_rule_number=prov_rule,
                        provenance_page=prov_page,
                    )

            if target_fmt and target_fmt == inspected.detected_format:
                return ValidationDecision(
                    classification=classification,
                    rule_policy_status=policy_status.value,
                    required_format_display=required_display,
                    primary_outcome=FileProcessingOutcome.ACTUAL_FORMAT_MISMATCH,
                    outcome_tags=[
                        FileProcessingOutcome.ACTUAL_FORMAT_MISMATCH.value,
                        FileProcessingOutcome.MANUAL_REVIEW_REQUIRED.value,
                    ],
                    should_convert=False,
                    copy_unchanged_to_stage1=True,
                    action_summary="Mismatch recorded — preserved unchanged (no silent rename)",
                    reason=(
                        f"{mismatch_note} Actual content is already {target_fmt.upper()}, so no "
                        "format conversion was fabricated and the file was not silently renamed. "
                        "Flagged for manual review."
                    ),
                    provenance_rule_number=prov_rule,
                    provenance_page=prov_page,
                )

        # Unspecified or unclassified deliverable with extension mismatch -> preserve & flag
        return ValidationDecision(
            classification=classification,
            rule_policy_status=policy_status.value,
            required_format_display=required_display,
            primary_outcome=FileProcessingOutcome.ACTUAL_FORMAT_MISMATCH,
            outcome_tags=[
                FileProcessingOutcome.ACTUAL_FORMAT_MISMATCH.value,
                FileProcessingOutcome.MANUAL_REVIEW_REQUIRED.value,
            ],
            should_convert=False,
            copy_unchanged_to_stage1=True,
            action_summary="Mismatch recorded — preserved unchanged, manual review required",
            reason=(
                f"{mismatch_note} No explicit conversion target is established for {config_name}; "
                "file preserved unchanged without silent renaming."
            ),
            provenance_rule_number=prov_rule,
            provenance_page=prov_page,
        )

    @staticmethod
    def _format_required_display(deliverable) -> str:
        if deliverable is None:
            return "Unspecified"
        if deliverable.extension_status == RuleStatus.ALLOWED and deliverable.permitted_extensions:
            return ", ".join(deliverable.permitted_extensions)
        if deliverable.extension_status == RuleStatus.CONDITIONAL:
            if deliverable.permitted_extensions:
                return f"{', '.join(deliverable.permitted_extensions)} (or native software file)"
            return "Native software file (unspecified extension)"
        return "Unspecified (Manual Review Required)"
