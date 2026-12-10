from enum import StrEnum
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, field_validator


RULEBOOK_TITLE = "Inter IIT Cultural Meet 9.0 — Digital Arts Cup Official Rulebook"
RULEBOOK_RELATIVE_PATH = "backend/rules/source/iicm_9.0_design_rulebook.pdf"
RULEBOOK_EVENT_DATES = "25th to 29th December, 2026"
RULEBOOK_VENUE = "IIT Mandi"
RULEBOOK_MIN_PAGE = 1
RULEBOOK_MAX_PAGE = 11


class InterpretationType(StrEnum):
    """Indicates how directly a structured rule maps to the official rulebook wording."""

    EXPLICIT = "explicit"
    INFERRED = "inferred"
    AMBIGUOUS = "ambiguous"


class RulebookSource(BaseModel):
    """Metadata tying a competition configuration back to the authoritative PDF."""

    model_config = ConfigDict(extra="forbid")

    document_title: str = Field(default=RULEBOOK_TITLE)
    source_path: str = Field(default=RULEBOOK_RELATIVE_PATH)
    event_dates: str = Field(default=RULEBOOK_EVENT_DATES)
    venue: str = Field(default=RULEBOOK_VENUE)
    pages: list[int] = Field(..., min_length=1)

    @field_validator("pages")
    @classmethod
    def validate_pages(cls, value: list[int]) -> list[int]:
        for page in value:
            if not (RULEBOOK_MIN_PAGE <= page <= RULEBOOK_MAX_PAGE):
                raise ValueError(
                    f"Rulebook page {page} out of valid range "
                    f"[{RULEBOOK_MIN_PAGE}, {RULEBOOK_MAX_PAGE}]"
                )
        return sorted(set(value))


class RuleProvenance(BaseModel):
    """
    Full audit provenance for an encoded competition rule or requirement.

    Every rule preserves its source page, rule number (if present), verbatim wording
    from the PDF, structured interpretation, and interpretation certainty.
    """

    model_config = ConfigDict(extra="forbid")

    competition_id: str = Field(..., min_length=1)
    page: int = Field(..., ge=RULEBOOK_MIN_PAGE, le=RULEBOOK_MAX_PAGE)
    rule_number: str | None = Field(
        default=None,
        description="Rule number or section label from the PDF (e.g. '7', '16.a', 'Header').",
    )
    original_text: str = Field(
        ...,
        min_length=1,
        description="Verbatim text preserved from the official PDF rulebook.",
    )
    structured_interpretation: str = Field(
        ...,
        min_length=1,
        description="Normalized engineering interpretation of the rule.",
    )
    interpretation_type: InterpretationType
    notes: str | None = None

    @field_validator("original_text", "structured_interpretation")
    @classmethod
    def strip_non_empty(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Provenance text fields must not be blank.")
        return cleaned


def resolve_rulebook_pdf_path() -> Path | None:
    """Locate the authoritative PDF relative to the backend root if present on disk."""
    backend_root = Path(__file__).resolve().parents[2]
    candidates = [
        backend_root / "rules" / "source" / "iicm_9.0_design_rulebook.pdf",
        backend_root.parent / "backend" / "rules" / "source" / "iicm_9.0_design_rulebook.pdf",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None
