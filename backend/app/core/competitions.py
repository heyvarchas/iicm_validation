from dataclasses import dataclass
from enum import StrEnum


class CompetitionKey(StrEnum):
    """Canonical identifiers for Inter IIT Cultural Meet 9.0 Digital Arts Cup competitions."""

    PHOTOSHOP_BATTLE = "photoshop_battle"
    SCULPTING_3D_BATTLE = "3d_sculpting_battle"
    GRAPHIC_DESIGN = "graphic_design_competition"
    ANIMATION_3D = "3d_animation_competition"
    DESIGN_MARATHON = "design_marathon"


@dataclass(frozen=True)
class CompetitionProfile:
    """
    Declarative competition metadata placeholder.

    Subsequent iterations will extend each profile with competition-specific
    format rules, naming conventions, reference policies, and AI-audit thresholds
    without scattering hardcoded conditionals across the codebase.
    """

    key: CompetitionKey
    name: str
    short_code: str
    category: str
    rules_configured: bool = False


COMPETITION_REGISTRY: dict[CompetitionKey, CompetitionProfile] = {
    CompetitionKey.PHOTOSHOP_BATTLE: CompetitionProfile(
        key=CompetitionKey.PHOTOSHOP_BATTLE,
        name="Photoshop Battle",
        short_code="PSB",
        category="2D Digital Manipulation",
    ),
    CompetitionKey.SCULPTING_3D_BATTLE: CompetitionProfile(
        key=CompetitionKey.SCULPTING_3D_BATTLE,
        name="3D Sculpting Battle",
        short_code="3DS",
        category="3D Modeling & Sculpting",
    ),
    CompetitionKey.GRAPHIC_DESIGN: CompetitionProfile(
        key=CompetitionKey.GRAPHIC_DESIGN,
        name="Graphic Design Competition",
        short_code="GDC",
        category="Visual Communication",
    ),
    CompetitionKey.ANIMATION_3D: CompetitionProfile(
        key=CompetitionKey.ANIMATION_3D,
        name="3D Animation Competition",
        short_code="3DA",
        category="3D Motion & Rendering",
    ),
    CompetitionKey.DESIGN_MARATHON: CompetitionProfile(
        key=CompetitionKey.DESIGN_MARATHON,
        name="Design Marathon",
        short_code="DMR",
        category="Multi-Stage Design Sprint",
    ),
}
