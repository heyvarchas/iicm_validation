from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.core.storage import StorageManager
from app.models.compliance import (
    FindingSeverity,
    RuleApplicability,
    RuleComplianceStatus,
)
from app.models.evidence import (
    EvidenceCategory,
    EvidenceVerificationStatus,
    OrganizerEvidence,
    OrganizerTimestampRecord,
    TimestampRecordType,
)
from app.processing.evidence.assets import (
    BaseAnimationComparisonItem,
    StockPackMatchSummary,
)
from app.models.stage2 import (
    ExtractedImage,
    FileRenameOperation,
    ImageSourceCandidate,
    ImageSourceSearchJob,
    Stage2Run,
)
from app.models.stage5 import (
    AIAssessmentEvidence,
    AIAssessmentMetric,
    AIAssessmentRun,
    Stage5Run,
)
from app.models.submission import FileOperation, Submission, SubmissionFile
from app.processing.naming_convention.config import IITCodeAssignment
from app.rules.models import CompetitionConfig

COMPLIANCE_JSON_REPORT_FILENAME = "compliance_report.json"
COMPLIANCE_PDF_REPORT_FILENAME = "compliance_report.pdf"

MANDATORY_REPORT_DISCLAIMER: str = (
    "This report is an automated compliance assessment intended to assist human evaluators. "
    "Automated findings are not a substitute for final human judgement. Potential violations "
    "and AI-generation indicators must not be treated as established misconduct without "
    "appropriate review."
)

UNSUPPORTED_PROPRIETARY_3D_EXTENSIONS: frozenset[str] = frozenset(
    {".zpr", ".ztl", ".c4d", ".ma", ".mb", ".nom"}
)
SUPPORTED_3D_EXTENSIONS: frozenset[str] = frozenset(
    {".blend", ".obj", ".stl", ".glb", ".gltf", ".fbx"}
)
ALL_3D_EXTENSIONS: frozenset[str] = (
    UNSUPPORTED_PROPRIETARY_3D_EXTENSIONS | SUPPORTED_3D_EXTENSIONS | {".3ds", ".dae", ".hip"}
)
DESIGN_SOURCE_EXTENSIONS: frozenset[str] = frozenset(
    {".psd", ".psb", ".ai", ".eps", ".xcf", ".kra", ".fig", ".xd", ".indd", ".cdr", ".afdesign", ".afphoto"}
)


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass
class EvidenceItemDraft:
    """Single traceable evidence item backing a rule compliance evaluation."""

    source_stage: str  # submission | stage1 | stage2 | stage5 | rulebook
    evidence_type: str
    evidence_description: str
    source_file_id: str | None = None
    source_filename: str | None = None
    technical_details: dict[str, Any] = field(default_factory=dict)
    document_page: int | None = None
    video_timestamp_seconds: float | None = None
    rulebook_page: int | None = None


@dataclass
class PenaltyReference:
    """Exact rulebook penalty reference attached to a rule evaluation without invention."""

    penalty_id: str
    penalty_name: str
    penalty_wording: str
    penalty_page: int
    penalty_condition: str
    penalty_details: dict[str, Any] = field(default_factory=dict)


@dataclass
class RuleEvaluationDraft:
    """Complete pre-persistence evaluation result for a single competition rule."""

    rule_id: str
    competition_id: str
    rule_title: str
    rule_category: str
    rule_policy_status: str
    rulebook_page: int
    rule_number: str | None
    original_wording: str
    interpretation: str
    applicability: RuleApplicability
    applicability_reason: str
    compliance_status: RuleComplianceStatus
    severity: FindingSeverity
    explanation: str
    requires_human_review: bool
    manual_review_action: str | None = None
    is_ambiguous: bool = False
    ambiguity_notes: str | None = None
    conflicting_rule_ids: list[str] = field(default_factory=list)
    evidence_items: list[EvidenceItemDraft] = field(default_factory=list)
    related_file_ids: list[str] = field(default_factory=list)
    related_stages: list[str] = field(default_factory=list)
    penalty: PenaltyReference | None = None
    evaluated_at: datetime = field(default_factory=utc_now)


@dataclass
class FileEvidenceSummary:
    """Unified Stage 1 + Stage 2 + Stage 5 evidence snapshot for one submission file."""

    file: SubmissionFile
    rename_op: FileRenameOperation | None = None
    extracted_images: list[ExtractedImage] = field(default_factory=list)
    search_jobs: list[ImageSourceSearchJob] = field(default_factory=list)
    high_confidence_matches: list[tuple[ExtractedImage, ImageSourceSearchJob, ImageSourceCandidate]] = field(
        default_factory=list
    )
    all_candidates: list[tuple[ExtractedImage, ImageSourceSearchJob, ImageSourceCandidate]] = field(
        default_factory=list
    )
    ai_run: AIAssessmentRun | None = None
    ai_metrics: list[AIAssessmentMetric] = field(default_factory=list)
    ai_evidence: list[AIAssessmentEvidence] = field(default_factory=list)
    stage1_operations: list[FileOperation] = field(default_factory=list)

    # Derived technical observations (strictly factual, read-only)
    final_filename: str = ""
    final_extension: str = ""
    effective_format: str = ""
    is_corrupted: bool = False
    was_converted: bool = False
    conversion_failed: bool = False
    pdf_word_count: int | None = None
    pdf_page_count: int | None = None
    video_duration_seconds: float | None = None
    video_audio_streams: int | None = None
    psd_layer_count: int | None = None
    psd_text_layer_count: int | None = None
    psd_software_tags: list[str] = field(default_factory=list)
    psd_is_psb: bool = False
    three_d_is_unsupported_proprietary: bool = False
    three_d_geometry_summary: dict[str, Any] = field(default_factory=dict)
    in_raw_subfolder: bool = False


@dataclass
class OrganizerEvidenceContext:
    """
    Consolidated, read-only, competition-isolated organizer evidence available during
    Itch 6/7 compliance evaluation for a single submission.
    """

    evidence_items: list[OrganizerEvidence] = field(default_factory=list)
    timestamp_records: list[OrganizerTimestampRecord] = field(default_factory=list)
    stock_pack_matches: StockPackMatchSummary = field(
        default_factory=lambda: StockPackMatchSummary(
            packs_available=0, verified_packs_available=0, total_catalogued_assets=0
        )
    )
    base_animation_comparisons: list[BaseAnimationComparisonItem] = field(default_factory=list)
    requirements_status: list[dict[str, Any]] = field(default_factory=list)
    missing_categories: list[str] = field(default_factory=list)
    unmatched_competition_evidence_count: int = 0
    unmatched_competition_timestamp_records_count: int = 0

    def by_category(self, category: EvidenceCategory) -> list[OrganizerEvidence]:
        return [e for e in self.evidence_items if e.evidence_category == category.value]

    def verified_by_category(self, category: EvidenceCategory) -> list[OrganizerEvidence]:
        return [
            e
            for e in self.evidence_items
            if e.evidence_category == category.value
            and e.verification_status == EvidenceVerificationStatus.VERIFIED.value
        ]

    @property
    def screenshot_timestamp_records(self) -> list[OrganizerTimestampRecord]:
        return [
            r
            for r in self.timestamp_records
            if r.record_type == TimestampRecordType.SCREENSHOT_TIMESTAMP.value
            and r.verification_status != EvidenceVerificationStatus.REJECTED.value
        ]

    @property
    def verified_screenshot_timestamp_records(self) -> list[OrganizerTimestampRecord]:
        return [
            r
            for r in self.screenshot_timestamp_records
            if r.verification_status == EvidenceVerificationStatus.VERIFIED.value
        ]

    @property
    def portal_timestamp_records(self) -> list[OrganizerTimestampRecord]:
        return [
            r
            for r in self.timestamp_records
            if r.record_type == TimestampRecordType.PORTAL_SUBMISSION_TIMESTAMP.value
            and r.verification_status != EvidenceVerificationStatus.REJECTED.value
        ]

    @property
    def verified_portal_timestamp_records(self) -> list[OrganizerTimestampRecord]:
        return [
            r
            for r in self.portal_timestamp_records
            if r.verification_status == EvidenceVerificationStatus.VERIFIED.value
        ]

    @property
    def alpha_map_proofs(self) -> list[OrganizerEvidence]:
        return self.by_category(EvidenceCategory.ALPHA_MAP_PROOF)

    @property
    def manual_evidence(self) -> list[OrganizerEvidence]:
        return [
            e
            for e in self.by_category(EvidenceCategory.MANUAL_EVALUATOR_EVIDENCE)
            if e.verification_status != EvidenceVerificationStatus.REJECTED.value
        ]


@dataclass
class EvaluationContext:
    """All consolidated Stage 1, Stage 2, Stage 5, Organizer Evidence, and rulebook inputs for one submission."""

    submission: Submission
    competition: CompetitionConfig
    stage2_run: Stage2Run | None
    stage5_run: Stage5Run | None
    files: list[FileEvidenceSummary]
    files_by_id: dict[str, FileEvidenceSummary]
    iit_assignment: IITCodeAssignment
    event_code: str
    stage1_available: bool
    stage2_available: bool
    stage5_available: bool
    red_flag_threshold: float
    partial_warnings: list[str] = field(default_factory=list)
    has_raw_subfolder: bool = False
    uploaded_as_zip: bool = False
    storage: StorageManager | None = None
    resolved_disk_paths: dict[str, Path] = field(default_factory=dict)
    organizer_evidence: OrganizerEvidenceContext = field(default_factory=OrganizerEvidenceContext)
