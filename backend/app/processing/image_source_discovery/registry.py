from pathlib import Path

from app.core.config import Settings, get_settings
from app.processing.image_source_discovery.base import (
    ProviderCallStatus,
    ProviderSearchResult,
    ReverseImageSearchProvider,
)
from app.processing.image_source_discovery.google_vision import GoogleVisionWebDetectionProvider
from app.processing.image_source_discovery.tineye import TinEyeReverseImageProvider


class DisabledReverseImageProvider(ReverseImageSearchProvider):
    """Explicit unconfigured provider that never fabricates search results."""

    provider_name = "none"

    def is_configured(self) -> tuple[bool, str]:
        return (
            False,
            "Reverse image search is disabled (REVERSE_IMAGE_SEARCH_PROVIDER=none). "
            "Configure google_vision (GOOGLE_VISION_API_KEY) or tineye (TINEYE_API_KEY) in .env.",
        )

    def search_image(
        self,
        image_path: Path,
        *,
        mime_type: str | None = None,
    ) -> ProviderSearchResult:
        _, msg = self.is_configured()
        return ProviderSearchResult(
            provider_name=self.provider_name,
            status=ProviderCallStatus.NOT_CONFIGURED,
            error_code="provider_disabled",
            error_message=msg,
        )


def get_reverse_image_search_provider(
    settings: Settings | None = None,
) -> ReverseImageSearchProvider:
    """Resolve the active reverse-image search provider from centralized Settings."""
    cfg = settings or get_settings()
    name = (cfg.reverse_image_search_provider or "none").strip().lower()
    if name == "google_vision":
        return GoogleVisionWebDetectionProvider(cfg)
    if name == "tineye":
        return TinEyeReverseImageProvider(cfg)
    return DisabledReverseImageProvider()
