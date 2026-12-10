from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class ConversionRequest:
    source_path: Path
    target_path: Path
    source_format: str
    target_format: str
    failed_artifacts_dir: Path | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class ConversionResult:
    success: bool
    converter_name: str
    source_format: str
    target_format: str
    output_path: Path | None = None
    output_size_bytes: int | None = None
    output_sha256: str | None = None
    details: dict[str, Any] = field(default_factory=dict)
    error_message: str | None = None
    failed_artifact_path: Path | None = None


class BaseConverter(ABC):
    """Abstract interface for format-specific Stage 1 converters."""

    name: str = "base"

    @abstractmethod
    def supported_pairs(self) -> set[tuple[str, str]]:
        """Return all (source_format, target_format) pairs this converter supports."""

    def can_convert(self, source_format: str, target_format: str) -> bool:
        return (source_format.lower(), target_format.lower()) in self.supported_pairs()

    @abstractmethod
    def convert(self, request: ConversionRequest) -> ConversionResult:
        """Convert source_path to target_path without modifying source_path."""
