from sqlalchemy.orm import Session

from app.models.stage2 import FileRenameOperation, RenameStatus, Stage2Run
from app.models.submission import FileOperation
from app.processing.naming_convention.renamer import BatchRenameResult


def persist_rename_audit(
    db: Session,
    *,
    submission_id: str,
    stage2_run: Stage2Run,
    batch_result: BatchRenameResult,
) -> list[FileRenameOperation]:
    """
    Persist `FileRenameOperation` rows and append Stage 2 `FileOperation` audit records
    without mutating any Stage 1 history.
    """
    records: list[FileRenameOperation] = []

    for outcome in batch_result.outcomes:
        rec = FileRenameOperation(
            submission_id=submission_id,
            stage2_run_id=stage2_run.id,
            file_id=outcome.file_id,
            competition_id=outcome.competition_id,
            event_code=outcome.event_code,
            iit_code=outcome.iit_code,
            is_temporary_iit_code=outcome.is_temporary_iit_code,
            original_path=outcome.original_path,
            original_filename=outcome.original_filename,
            stage1_path=outcome.stage1_path,
            stage1_filename=outcome.stage1_filename,
            expected_prefix=outcome.expected_prefix,
            final_path=outcome.final_path,
            final_filename=outcome.final_filename,
            compliance_issue=outcome.compliance_issue.value,
            was_already_compliant=outcome.was_already_compliant,
            rename_occurred=outcome.rename_occurred,
            collision_detected=outcome.collision_detected,
            collision_resolution=outcome.collision_resolution,
            status=outcome.status.value,
            reason=outcome.reason,
            error_message=outcome.error_message,
            source_sha256=outcome.source_sha256,
            final_sha256=outcome.final_sha256,
            included_in_download=outcome.included_in_download,
            details_json=outcome.details,
        )
        db.add(rec)
        records.append(rec)

        op_type = {
            RenameStatus.ALREADY_COMPLIANT: "naming_already_compliant",
            RenameStatus.RENAMED: "naming_renamed",
            RenameStatus.RENAMED_WITH_COLLISION_SUFFIX: "naming_renamed_collision",
            RenameStatus.SKIPPED_EXCLUDED: "naming_skipped_excluded",
            RenameStatus.FAILED: "naming_rename_failed",
        }[outcome.status]

        db.add(
            FileOperation(
                submission_id=submission_id,
                file_id=outcome.file_id,
                stage="stage2",
                operation_type=op_type,
                original_filename=outcome.stage1_filename or outcome.original_filename,
                resulting_filename=outcome.final_filename,
                source_format=None,
                target_format=None,
                source_sha256=outcome.source_sha256,
                resulting_sha256=outcome.final_sha256,
                success=outcome.status != RenameStatus.FAILED,
                explanation=outcome.reason,
                details_json={
                    "stage2_run_id": stage2_run.id,
                    "competition_id": outcome.competition_id,
                    "event_code": outcome.event_code,
                    "iit_code": outcome.iit_code,
                    "is_temporary_iit_code": outcome.is_temporary_iit_code,
                    "original_path": outcome.original_path,
                    "stage1_path": outcome.stage1_path,
                    "final_path": outcome.final_path,
                    "compliance_issue": outcome.compliance_issue.value,
                    "collision_detected": outcome.collision_detected,
                    "collision_resolution": outcome.collision_resolution,
                    "error_message": outcome.error_message,
                },
            )
        )

    stage2_run.total_files_inspected = batch_result.total_files_inspected
    stage2_run.already_compliant_files = batch_result.already_compliant_files
    stage2_run.renamed_files = batch_result.renamed_files
    stage2_run.failed_renames = batch_result.failed_renames
    stage2_run.collision_count = batch_result.collision_count
    stage2_run.skipped_files = batch_result.skipped_files
    db.flush()
    return records
