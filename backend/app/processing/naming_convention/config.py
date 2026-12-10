from dataclasses import dataclass

from app.core.config import Settings, get_settings

# Authoritative, centrally configured competition ID -> official event code mapping.
OFFICIAL_EVENT_CODES: dict[str, str] = {
    "photoshop_battle": "PSB",
    "design_marathon": "DM",
    "3d_animation_competition": "O3DA",
    "3d_sculpting_battle": "3DS",
    "graphic_design_competition": "OGD",
}

OFFICIAL_COMPETITION_NAMES: dict[str, str] = {
    "photoshop_battle": "Photoshop Battle",
    "design_marathon": "Design Marathon",
    "3d_animation_competition": "Online 3D Animation",
    "3d_sculpting_battle": "3D Sculpting",
    "graphic_design_competition": "Online Graphic Design",
}

ALL_KNOWN_EVENT_CODES: frozenset[str] = frozenset(OFFICIAL_EVENT_CODES.values())


@dataclass(frozen=True)
class IITCodeAssignment:
    """Resolved IIT code for a submission/event, preserving temporary vs confirmed status."""

    iit_code: str
    is_temporary: bool
    source: str
    note: str


class NamingConventionConfig:
    """
    Central, configurable naming convention module for Stage 2.

    Official format: `<IIT_CODE>_<EVENT_CODE>_<ORIGINAL_FILENAME>`
    - Confirmed IIT code (online / confirmed events): configured via `IIT_CODE` (default: `47`).
    - Fixed temporary IIT code (offline events awaiting official release): configured via
      `TEMPORARY_IIT_CODE` (default: `37`). Random IIT codes are never generated.
    """

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()

    @property
    def event_codes(self) -> dict[str, str]:
        return dict(OFFICIAL_EVENT_CODES)

    def get_event_code(self, competition_id: str) -> str:
        code = OFFICIAL_EVENT_CODES.get(competition_id)
        if not code:
            raise ValueError(
                f"No official event code configured for competition '{competition_id}'. "
                f"Known competitions: {', '.join(sorted(OFFICIAL_EVENT_CODES))}"
            )
        return code

    @staticmethod
    def build_prefix(iit_code: str, event_code: str) -> str:
        clean_iit = str(iit_code).strip()
        clean_event = str(event_code).strip()
        if not clean_iit or not clean_event:
            raise ValueError("Both iit_code and event_code must be non-empty.")
        return f"{clean_iit}_{clean_event}_"

    def is_temporary_configured_for(self, competition_id: str) -> bool:
        """
        Return True if the given competition currently uses the fixed temporary IIT code
        (driven purely by centralized configuration, never guessed).
        """
        overrides = self.settings.competition_iit_codes_map
        if competition_id in overrides:
            return False
        if competition_id in self.settings.temporary_iit_code_competitions_set:
            return True
        return self.settings.iit_code_status.strip().lower() == "temporary"

    def resolve_iit_code(
        self,
        competition_id: str,
        *,
        existing_temporary_code: str | None = None,
    ) -> IITCodeAssignment:
        """
        Resolve the IIT code for a submission/competition without ever generating random codes.

        - If an explicit per-competition override is configured via `COMPETITION_IIT_CODES`,
          return it as a confirmed code.
        - If the competition (or global status) is configured as temporary, reuse
          `existing_temporary_code` if persisted on this submission so Stage 2 reruns
          remain consistent; otherwise return the fixed configured `TEMPORARY_IIT_CODE` (default: '37').
        - Otherwise return the confirmed configured `IIT_CODE` (default: '47').
        """
        overrides = self.settings.competition_iit_codes_map
        if competition_id in overrides:
            code = overrides[competition_id]
            return IITCodeAssignment(
                iit_code=code,
                is_temporary=False,
                source="competition_override",
                note=(
                    f"Using confirmed competition-specific IIT code '{code}' "
                    f"for '{competition_id}'."
                ),
            )

        if self.is_temporary_configured_for(competition_id):
            if existing_temporary_code and str(existing_temporary_code).strip():
                reused = str(existing_temporary_code).strip()
                return IITCodeAssignment(
                    iit_code=reused,
                    is_temporary=True,
                    source="reused_temporary",
                    note=(
                        f"TEMPORARY IIT CODE '{reused}' persisted from submission metadata for "
                        f"'{competition_id}'. Not an officially confirmed IIT code; replace via "
                        "COMPETITION_IIT_CODES or update TEMPORARY_IIT_CODE_COMPETITIONS once confirmed."
                    ),
                )
            fixed_temp = self.settings.temporary_iit_code.strip()
            return IITCodeAssignment(
                iit_code=fixed_temp,
                is_temporary=True,
                source="configured_temporary",
                note=(
                    f"TEMPORARY fixed IIT code '{fixed_temp}' assigned for offline event "
                    f"'{competition_id}' awaiting its official IIT code. Replace via "
                    "COMPETITION_IIT_CODES or update TEMPORARY_IIT_CODE_COMPETITIONS once confirmed."
                ),
            )

        confirmed_code = self.settings.iit_code.strip()
        return IITCodeAssignment(
            iit_code=confirmed_code,
            is_temporary=False,
            source="configured_default",
            note=f"Using confirmed configured IIT code '{confirmed_code}'.",
        )

    def public_summary(self) -> dict:
        """Return safe, non-secret public view of naming convention configuration."""
        return {
            "pattern": "<IIT_CODE>_<EVENT_CODE>_<ORIGINAL_FILENAME>",
            "default_iit_code": self.settings.iit_code,
            "temporary_iit_code": self.settings.temporary_iit_code,
            "default_iit_code_status": self.settings.iit_code_status,
            "temporary_competitions": sorted(self.settings.temporary_iit_code_competitions_set),
            "competition_iit_code_overrides": self.settings.competition_iit_codes_map,
            "event_codes": [
                {
                    "competition_id": comp_id,
                    "event_code": event_code,
                    "competition_name": OFFICIAL_COMPETITION_NAMES.get(comp_id, comp_id),
                    "uses_temporary_iit_code": self.is_temporary_configured_for(comp_id),
                    "iit_code_status": (
                        "TEMPORARY" if self.is_temporary_configured_for(comp_id) else "CONFIRMED"
                    ),
                    "configured_iit_code": (
                        self.settings.competition_iit_codes_map.get(
                            comp_id,
                            self.settings.temporary_iit_code
                            if self.is_temporary_configured_for(comp_id)
                            else self.settings.iit_code,
                        )
                    ),
                }
                for comp_id, event_code in OFFICIAL_EVENT_CODES.items()
            ],
        }
