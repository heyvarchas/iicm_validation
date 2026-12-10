from dataclasses import dataclass
from enum import StrEnum
import re

from app.processing.naming_convention.config import (
    ALL_KNOWN_EVENT_CODES,
    NamingConventionConfig,
)

# Detects an existing prefix looking like `<DIGITS>_<ALNUM_EVENT_CODE>_<rest>`
_PREFIX_SHAPE_RE = re.compile(r"^(\d+)_([A-Za-z0-9]{2,6})_(.+)$")


class ComplianceIssue(StrEnum):
    """Specific naming compliance classification for auditability."""

    COMPLIANT = "compliant"
    MISSING_PREFIX = "missing_prefix"
    INCORRECT_IIT_CODE = "incorrect_iit_code"
    INCORRECT_EVENT_CODE = "incorrect_event_code"
    INCORRECT_PREFIX = "incorrect_prefix"


@dataclass(frozen=True)
class NamingValidationResult:
    """Result of validating a single filename against `<IIT_CODE>_<EVENT_CODE>_<ORIGINAL>`."""

    original_filename: str
    expected_iit_code: str
    expected_event_code: str
    expected_prefix: str
    is_compliant: bool
    compliance_issue: ComplianceIssue
    proposed_filename: str
    detected_iit_code: str | None = None
    detected_event_code: str | None = None
    reason: str = ""


class NamingConventionValidator:
    """
    Validates filenames against `<IIT_CODE>_<EVENT_CODE>_<ORIGINAL_FILENAME>`.

    Rules:
    - If filename already starts with the exact expected prefix `<IIT_CODE>_<EVENT_CODE>_`
      (and has a non-empty remainder), it is compliant and left unchanged (idempotent).
    - Otherwise, the expected prefix is prepended while preserving the original filename,
      all dots, Unicode characters, and file extension verbatim.
    - Diagnostic fields clearly record whether the prefix was missing, had a wrong IIT
      code, had a wrong event code, or both.
    """

    def validate(
        self,
        filename: str,
        *,
        expected_iit_code: str,
        expected_event_code: str,
    ) -> NamingValidationResult:
        if not filename or "/" in filename or "\\" in filename:
            raise ValueError(
                f"Expected a basename without directory separators, got '{filename}'."
            )

        expected_prefix = NamingConventionConfig.build_prefix(
            expected_iit_code, expected_event_code
        )

        # Idempotent exact prefix check
        if filename.startswith(expected_prefix) and len(filename) > len(expected_prefix):
            return NamingValidationResult(
                original_filename=filename,
                expected_iit_code=expected_iit_code,
                expected_event_code=expected_event_code,
                expected_prefix=expected_prefix,
                is_compliant=True,
                compliance_issue=ComplianceIssue.COMPLIANT,
                proposed_filename=filename,
                detected_iit_code=expected_iit_code,
                detected_event_code=expected_event_code,
                reason=(
                    f"Filename '{filename}' already begins with required prefix "
                    f"'{expected_prefix}'; left unchanged."
                ),
            )

        proposed_filename = f"{expected_prefix}{filename}"
        match = _PREFIX_SHAPE_RE.match(filename)
        if match:
            found_iit, found_event, _rest = match.groups()
            found_event_upper = found_event.upper()
            iit_matches = found_iit == expected_iit_code
            event_matches = found_event == expected_event_code

            if not iit_matches and (
                event_matches or found_event_upper in ALL_KNOWN_EVENT_CODES
            ):
                if event_matches:
                    return NamingValidationResult(
                        original_filename=filename,
                        expected_iit_code=expected_iit_code,
                        expected_event_code=expected_event_code,
                        expected_prefix=expected_prefix,
                        is_compliant=False,
                        compliance_issue=ComplianceIssue.INCORRECT_IIT_CODE,
                        proposed_filename=proposed_filename,
                        detected_iit_code=found_iit,
                        detected_event_code=found_event,
                        reason=(
                            f"Filename '{filename}' uses IIT code '{found_iit}' instead of "
                            f"expected '{expected_iit_code}'. Prepended '{expected_prefix}' "
                            "while preserving the original filename."
                        ),
                    )
                return NamingValidationResult(
                    original_filename=filename,
                    expected_iit_code=expected_iit_code,
                    expected_event_code=expected_event_code,
                    expected_prefix=expected_prefix,
                    is_compliant=False,
                    compliance_issue=ComplianceIssue.INCORRECT_PREFIX,
                    proposed_filename=proposed_filename,
                    detected_iit_code=found_iit,
                    detected_event_code=found_event,
                    reason=(
                        f"Filename '{filename}' uses prefix '{found_iit}_{found_event}_' "
                        f"instead of expected '{expected_prefix}'. Prepended '{expected_prefix}' "
                        "while preserving the original filename."
                    ),
                )

            if iit_matches and not event_matches:
                return NamingValidationResult(
                    original_filename=filename,
                    expected_iit_code=expected_iit_code,
                    expected_event_code=expected_event_code,
                    expected_prefix=expected_prefix,
                    is_compliant=False,
                    compliance_issue=ComplianceIssue.INCORRECT_EVENT_CODE,
                    proposed_filename=proposed_filename,
                    detected_iit_code=found_iit,
                    detected_event_code=found_event,
                    reason=(
                        f"Filename '{filename}' uses event code '{found_event}' instead of "
                        f"expected '{expected_event_code}'. Prepended '{expected_prefix}' "
                        "while preserving the original filename."
                    ),
                )

        return NamingValidationResult(
            original_filename=filename,
            expected_iit_code=expected_iit_code,
            expected_event_code=expected_event_code,
            expected_prefix=expected_prefix,
            is_compliant=False,
            compliance_issue=ComplianceIssue.MISSING_PREFIX,
            proposed_filename=proposed_filename,
            detected_iit_code=None,
            detected_event_code=None,
            reason=(
                f"Filename '{filename}' is missing required prefix '{expected_prefix}'. "
                f"Standardised to '{proposed_filename}'."
            ),
        )
