from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
import shutil
from typing import Any

from app.core.storage import StorageManager
from app.models.stage2 import RenameStatus
from app.processing.inspection.file_inspector import compute_sha256
from app.processing.naming_convention.collision import CollisionResolver
from app.processing.naming_convention.config import (
    IITCodeAssignment,
    NamingConventionConfig,
)
from app.processing.naming_convention.validator import (
    ComplianceIssue,
    NamingConventionValidator,
)


@dataclass(frozen=True)
class RenameCandidateInput:
    """Input descriptor for a single file entering Stage 2 naming standardization."""

    file_id: str
    original_path: str
    original_filename: str
    source_relative_path: str | None  # Current path inside source_dir (Stage 1 or Stage 2 on re-run)
    source_absolute_path: Path | None
    included_in_download: bool
    source_sha256: str | None = None
    exclusion_reason: str | None = None


@dataclass
class FileRenameOutcome:
    """Full auditable result of validating and copying/renaming one file."""

    file_id: str
    competition_id: str
    event_code: str
    iit_code: str
    is_temporary_iit_code: bool
    original_path: str
    original_filename: str
    stage1_path: str | None
    stage1_filename: str | None
    expected_prefix: str
    final_path: str | None
    final_filename: str | None
    compliance_issue: ComplianceIssue
    was_already_compliant: bool
    rename_occurred: bool
    collision_detected: bool
    collision_resolution: str | None
    status: RenameStatus
    reason: str
    error_message: str | None = None
    source_sha256: str | None = None
    final_sha256: str | None = None
    included_in_download: bool = False
    details: dict[str, Any] = field(default_factory=dict)


@dataclass
class BatchRenameResult:
    """Aggregated Stage 2 naming standardization output for a submission."""

    competition_id: str
    event_code: str
    iit_assignment: IITCodeAssignment
    expected_prefix: str
    outcomes: list[FileRenameOutcome]
    total_files_inspected: int = 0
    already_compliant_files: int = 0
    renamed_files: int = 0
    failed_renames: int = 0
    collision_count: int = 0
    skipped_files: int = 0


class Stage2Renamer:
    """
    Non-destructive, idempotent Stage 2 file renamer.

    - Preserves original uploads and Stage 1 outputs immutably.
    - Writes standardized copies into `target_dir` (`storage/processed/{id}/stage2/`).
    - Preserves directory hierarchy verbatim (never renames directories).
    - Preserves file contents verbatim (verifies SHA-256 unchanged).
    - Resolves filename collisions safely without ever overwriting another file.
    """

    def __init__(
        self,
        *,
        storage: StorageManager,
        config: NamingConventionConfig | None = None,
        validator: NamingConventionValidator | None = None,
    ) -> None:
        self.storage = storage
        self.config = config or NamingConventionConfig()
        self.validator = validator or NamingConventionValidator()

    def process_files(
        self,
        *,
        competition_id: str,
        candidates: list[RenameCandidateInput],
        target_dir: Path,
        existing_temporary_code: str | None = None,
    ) -> BatchRenameResult:
        event_code = self.config.get_event_code(competition_id)
        iit_assignment = self.config.resolve_iit_code(
            competition_id,
            existing_temporary_code=existing_temporary_code,
        )
        expected_prefix = self.config.build_prefix(iit_assignment.iit_code, event_code)

        # Stage into a clean temporary sibling directory first, then swap atomically
        # so re-runs (even if source_absolute_path points into target_dir) are safe & idempotent!
        staging_dir = target_dir.parent / f".{target_dir.name}_staging"
        if staging_dir.exists():
            shutil.rmtree(staging_dir, ignore_errors=True)
        staging_dir.mkdir(parents=True, exist_ok=True)

        # Validate every candidate first so already-compliant files reserve their paths
        # before renamed files claim targets (deterministic collision priority).
        included_validated: list[tuple[RenameCandidateInput, Any, PurePosixPath]] = []
        excluded_candidates: list[RenameCandidateInput] = []

        for item in sorted(candidates, key=lambda c: c.original_path):
            if not item.included_in_download or not item.source_relative_path or not item.source_absolute_path:
                excluded_candidates.append(item)
                continue
            src_posix = PurePosixPath(item.source_relative_path)
            validation = self.validator.validate(
                src_posix.name,
                expected_iit_code=iit_assignment.iit_code,
                expected_event_code=event_code,
            )
            included_validated.append((item, validation, src_posix))

        resolver = CollisionResolver()
        # Sort so compliant items claim their exact paths first, then non-compliant alphabetically
        priority_order = sorted(
            included_validated,
            key=lambda tup: (0 if tup[1].is_compliant else 1, tup[0].original_path),
        )

        outcomes_by_file_id: dict[str, FileRenameOutcome] = {}

        for item, validation, src_posix in priority_order:
            parent_dir = src_posix.parent
            desired_rel = (
                (parent_dir / validation.proposed_filename).as_posix()
                if str(parent_dir) != "."
                else validation.proposed_filename
            )
            collision_res = resolver.reserve_exact(desired_rel)

            try:
                if not item.source_absolute_path or not item.source_absolute_path.is_file():
                    raise FileNotFoundError(
                        f"Source file '{item.source_relative_path}' is missing on disk."
                    )

                source_sha = item.source_sha256 or compute_sha256(item.source_absolute_path)
                dest_disk_path = self.storage.safe_resolve_under(
                    staging_dir, collision_res.final_relative_path
                )
                dest_disk_path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(item.source_absolute_path, dest_disk_path)
                final_sha = compute_sha256(dest_disk_path)

                if final_sha != source_sha:
                    raise OSError(
                        f"Integrity mismatch after copying '{item.source_relative_path}': "
                        f"expected SHA-256 {source_sha}, got {final_sha}."
                    )

                rename_occurred = collision_res.final_filename != src_posix.name
                if validation.is_compliant and not collision_res.collision_detected:
                    status = RenameStatus.ALREADY_COMPLIANT
                    reason = validation.reason
                elif collision_res.collision_detected:
                    status = RenameStatus.RENAMED_WITH_COLLISION_SUFFIX
                    reason = f"{validation.reason} {collision_res.resolution_note}"
                else:
                    status = RenameStatus.RENAMED
                    reason = validation.reason

                outcomes_by_file_id[item.file_id] = FileRenameOutcome(
                    file_id=item.file_id,
                    competition_id=competition_id,
                    event_code=event_code,
                    iit_code=iit_assignment.iit_code,
                    is_temporary_iit_code=iit_assignment.is_temporary,
                    original_path=item.original_path,
                    original_filename=item.original_filename,
                    stage1_path=item.source_relative_path,
                    stage1_filename=src_posix.name,
                    expected_prefix=expected_prefix,
                    final_path=collision_res.final_relative_path,
                    final_filename=collision_res.final_filename,
                    compliance_issue=validation.compliance_issue,
                    was_already_compliant=validation.is_compliant,
                    rename_occurred=rename_occurred,
                    collision_detected=collision_res.collision_detected,
                    collision_resolution=collision_res.resolution_note,
                    status=status,
                    reason=reason,
                    source_sha256=source_sha,
                    final_sha256=final_sha,
                    included_in_download=True,
                    details={
                        "iit_code_source": iit_assignment.source,
                        "detected_iit_code": validation.detected_iit_code,
                        "detected_event_code": validation.detected_event_code,
                        "directory_preserved": str(parent_dir) != ".",
                        "content_sha256_verified_unchanged": True,
                    },
                )
            except Exception as exc:
                outcomes_by_file_id[item.file_id] = FileRenameOutcome(
                    file_id=item.file_id,
                    competition_id=competition_id,
                    event_code=event_code,
                    iit_code=iit_assignment.iit_code,
                    is_temporary_iit_code=iit_assignment.is_temporary,
                    original_path=item.original_path,
                    original_filename=item.original_filename,
                    stage1_path=item.source_relative_path,
                    stage1_filename=src_posix.name,
                    expected_prefix=expected_prefix,
                    final_path=None,
                    final_filename=None,
                    compliance_issue=validation.compliance_issue,
                    was_already_compliant=validation.is_compliant,
                    rename_occurred=False,
                    collision_detected=collision_res.collision_detected,
                    collision_resolution=collision_res.resolution_note,
                    status=RenameStatus.FAILED,
                    reason=f"Failed to standardize filename '{src_posix.name}'.",
                    error_message=f"{exc.__class__.__name__}: {exc}",
                    source_sha256=item.source_sha256,
                    final_sha256=None,
                    included_in_download=False,
                    details={"iit_code_source": iit_assignment.source},
                )

        # Record audit outcomes for Stage 1 excluded/corrupted/prohibited files without copying them
        for item in excluded_candidates:
            validation = self.validator.validate(
                item.original_filename,
                expected_iit_code=iit_assignment.iit_code,
                expected_event_code=event_code,
            )
            excl_note = (
                item.exclusion_reason
                or "Excluded during Stage 1 (corrupted, prohibited, or failed conversion); omitted from Stage 2 package."
            )
            outcomes_by_file_id[item.file_id] = FileRenameOutcome(
                file_id=item.file_id,
                competition_id=competition_id,
                event_code=event_code,
                iit_code=iit_assignment.iit_code,
                is_temporary_iit_code=iit_assignment.is_temporary,
                original_path=item.original_path,
                original_filename=item.original_filename,
                stage1_path=item.source_relative_path,
                stage1_filename=PurePosixPath(item.source_relative_path).name
                if item.source_relative_path
                else None,
                expected_prefix=expected_prefix,
                final_path=None,
                final_filename=None,
                compliance_issue=validation.compliance_issue,
                was_already_compliant=validation.is_compliant,
                rename_occurred=False,
                collision_detected=False,
                collision_resolution=None,
                status=RenameStatus.SKIPPED_EXCLUDED,
                reason=f"{excl_note} (Naming check: {validation.compliance_issue.value})",
                source_sha256=item.source_sha256,
                final_sha256=None,
                included_in_download=False,
                details={
                    "iit_code_source": iit_assignment.source,
                    "excluded_in_stage1": True,
                },
            )

        # Atomically replace target_dir with staging_dir
        if target_dir.exists():
            shutil.rmtree(target_dir, ignore_errors=True)
        staging_dir.rename(target_dir)

        ordered_outcomes = [
            outcomes_by_file_id[c.file_id]
            for c in sorted(candidates, key=lambda c: c.original_path)
            if c.file_id in outcomes_by_file_id
        ]

        result = BatchRenameResult(
            competition_id=competition_id,
            event_code=event_code,
            iit_assignment=iit_assignment,
            expected_prefix=expected_prefix,
            outcomes=ordered_outcomes,
            total_files_inspected=len(ordered_outcomes),
            already_compliant_files=sum(
                1 for o in ordered_outcomes if o.status == RenameStatus.ALREADY_COMPLIANT
            ),
            renamed_files=sum(
                1
                for o in ordered_outcomes
                if o.status
                in (RenameStatus.RENAMED, RenameStatus.RENAMED_WITH_COLLISION_SUFFIX)
            ),
            failed_renames=sum(
                1 for o in ordered_outcomes if o.status == RenameStatus.FAILED
            ),
            collision_count=sum(1 for o in ordered_outcomes if o.collision_detected),
            skipped_files=sum(
                1 for o in ordered_outcomes if o.status == RenameStatus.SKIPPED_EXCLUDED
            ),
        )
        return result
