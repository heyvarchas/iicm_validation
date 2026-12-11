from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.models.stage5 import AssessmentStatus, ScoreClassification

RED_FLAG_THRESHOLD: float = 70.0

RED_FLAG_WARNING: str = (
    "High AI-generation indicators detected. This assessment is not proof of AI "
    "generation and requires human review."
)

NOT_ASSESSABLE_MESSAGE: str = (
    "Not assessable — no reliable assessment method is currently available for this file type."
)

HUMAN_REVIEW_DISCLAIMER: str = (
    "AI-generation assessment scores and indicators are analytical aids, not proof of AI "
    "generation or rule violations. Composite heuristic indicators are not statistically "
    "calibrated probabilities. Missing metadata, clean grammar, high polygon counts, "
    "procedural modifiers, flattened layers, or coding style are never proof of AI authorship. "
    "All final evaluation decisions belong exclusively to human evaluators."
)


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass
class AssessmentContext:
    """Immutable context passed into a file-specific AI assessment engine."""

    submission_id: str
    file_id: str
    file_path: Path
    filename: str
    relative_path: str
    detected_format: str
    file_category: str
    original_extension: str
    size_bytes: int
    temp_dir: Path
    max_file_size_bytes: int = 250 * 1024 * 1024
    per_file_timeout_seconds: int = 60
    is_corrupted: bool = False
    corrupted_reason: str | None = None
    extra_metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class MetricRecord:
    """One measured forensic, structural, metadata, or detector metric."""

    metric_name: str
    metric_category: str
    correlation_group: str = "independent"
    metric_value_num: float | None = None
    metric_value_text: str | None = None
    metric_unit: str | None = None
    indicator_score: float | None = None  # 0..100 when contributing, None if purely observational
    weight: float = 1.0
    metric_interpretation: str = ""
    evidence_description: str = ""
    reliability: str = "observational"  # high | medium | low | observational
    limitations: str = ""
    detector_version: str | None = None
    contributes_to_score: bool = False
    details: dict[str, Any] = field(default_factory=dict)


@dataclass
class EvidenceRecord:
    """One supporting evidence observation tied to a specific location, timestamp, or page."""

    evidence_type: str
    evidence_description: str
    severity: str = "info"  # info | notice | warning | high_indicator
    file_location: str | None = None
    video_timestamp_seconds: float | None = None
    document_page: int | None = None
    supporting_metadata: dict[str, Any] = field(default_factory=dict)
    technical_details: dict[str, Any] = field(default_factory=dict)


@dataclass
class DetectorInfo:
    """Transparent metadata describing a detector or analytical model used."""

    detector_name: str
    model_version: str
    architecture: str
    intended_use: str
    supported_formats: list[str]
    deployment_mode: str  # local_forensic | local_ml | external_api
    is_calibrated_probability: bool = False
    configured: bool = True
    raw_output: dict[str, Any] = field(default_factory=dict)
    interpretation: str = ""
    known_limitations: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "detector_name": self.detector_name,
            "model_version": self.model_version,
            "architecture": self.architecture,
            "intended_use": self.intended_use,
            "supported_formats": list(self.supported_formats),
            "deployment_mode": self.deployment_mode,
            "is_calibrated_probability": self.is_calibrated_probability,
            "configured": self.configured,
            "raw_output": dict(self.raw_output),
            "interpretation": self.interpretation,
            "known_limitations": list(self.known_limitations),
        }


@dataclass
class EngineDescriptor:
    """Static + live readiness descriptor for a registered assessment engine."""

    engine_name: str
    display_name: str
    engine_version: str
    supported_file_types: list[str]
    availability: str  # available | degraded | disabled | unavailable
    configuration_status: str
    external_service_used: bool
    techniques: list[str]
    known_limitations: list[str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "engine_name": self.engine_name,
            "display_name": self.display_name,
            "engine_version": self.engine_version,
            "supported_file_types": list(self.supported_file_types),
            "availability": self.availability,
            "configuration_status": self.configuration_status,
            "external_service_used": self.external_service_used,
            "techniques": list(self.techniques),
            "known_limitations": list(self.known_limitations),
        }


@dataclass
class FileAssessmentResult:
    """Standardized return object from every file-specific AI assessment engine."""

    file_id: str
    filename: str
    relative_path: str
    file_type: str
    file_category: str
    engine_used: str
    engine_version: str
    assessment_status: AssessmentStatus
    evidence_sufficiency: AssessmentStatus
    sufficiency_reason: str
    overall_score: float | None = None
    score_type: str | None = None
    is_calibrated_probability: bool = False
    classification: ScoreClassification | None = None
    red_flag: bool = False
    red_flag_warning: str | None = None
    techniques_used: list[str] = field(default_factory=list)
    metrics: list[MetricRecord] = field(default_factory=list)
    evidence: list[EvidenceRecord] = field(default_factory=list)
    detectors: list[DetectorInfo] = field(default_factory=list)
    limitations: list[str] = field(default_factory=list)
    summary_message: str = ""
    error_message: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    started_at: datetime = field(default_factory=utc_now)
    completed_at: datetime = field(default_factory=utc_now)
