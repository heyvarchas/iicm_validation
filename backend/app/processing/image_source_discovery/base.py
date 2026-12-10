from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any


class ProviderCallStatus(StrEnum):
    """Canonical outcome of calling a reverse-image search provider."""

    OK = "ok"
    NOT_CONFIGURED = "not_configured"
    TIMEOUT = "timeout"
    RATE_LIMITED = "rate_limited"
    UNAVAILABLE = "unavailable"
    MALFORMED_RESPONSE = "malformed_response"
    ERROR = "error"


@dataclass(frozen=True)
class ProviderCandidate:
    """Raw candidate source returned by a reverse-image search provider."""

    source_page_url: str
    matched_image_url: str | None = None
    page_title: str | None = None
    match_type: str = "unknown"  # full_matching_image | partial_matching_image | exact_match | visually_similar_image
    raw_provider_score: float | None = None
    provider_rank: int = 0
    evidence: dict[str, Any] = field(default_factory=dict)


@dataclass
class ProviderSearchResult:
    """Structured response returned by a ReverseImageSearchProvider implementation."""

    provider_name: str
    status: ProviderCallStatus
    candidates: list[ProviderCandidate] = field(default_factory=list)
    error_code: str | None = None
    error_message: str | None = None
    raw_metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def success(self) -> bool:
        return self.status == ProviderCallStatus.OK


class ReverseImageSearchProvider(ABC):
    """Abstract provider interface decoupling Stage 2 from any single search API."""

    provider_name: str = "abstract"

    @abstractmethod
    def is_configured(self) -> tuple[bool, str]:
        """Return (configured, human_readable_status_message). Never expose secrets."""

    @abstractmethod
    def search_image(
        self,
        image_path: Path,
        *,
        mime_type: str | None = None,
    ) -> ProviderSearchResult:
        """Submit an image file to the reverse-image search API and return structured candidates."""
