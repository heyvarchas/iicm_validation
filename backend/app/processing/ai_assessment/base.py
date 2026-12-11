from abc import ABC, abstractmethod

from app.processing.ai_assessment.models import (
    AssessmentContext,
    EngineDescriptor,
    FileAssessmentResult,
)


class BaseAssessmentEngine(ABC):
    """Common interface implemented by every file-specific AI assessment engine."""

    engine_name: str = "base_engine"
    display_name: str = "Base Assessment Engine"
    engine_version: str = "1.0.0"

    @abstractmethod
    def supported_formats(self) -> set[str]:
        """Return canonical format names (or extensions) handled by this engine."""

    @abstractmethod
    def describe(self) -> EngineDescriptor:
        """Return current availability, supported formats, techniques, and limitations."""

    @abstractmethod
    def assess(self, context: AssessmentContext) -> FileAssessmentResult:
        """
        Execute read-only, file-specific assessment on `context.file_path`.
        Must NEVER mutate the input file or execute embedded scripts/macros.
        """
