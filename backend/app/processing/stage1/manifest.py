from datetime import datetime, timezone
import json
from pathlib import Path
import zipfile

from app.core.storage import StorageManager
from app.models.submission import Submission, SubmissionFile


MANIFEST_FILENAME = "stage1_processing_manifest.json"


def build_stage1_manifest(
    submission: Submission,
    files: list[SubmissionFile],
) -> dict:
    """
    Build a complete JSON audit manifest included in every downloadable processed ZIP.
    Explicitly documents every included file, every conversion, and every omitted/failed file.
    """
    included_entries = []
    omitted_entries = []

    for f in files:
        entry = {
            "file_id": f.id,
            "original_path": f.original_path,
            "original_filename": f.original_filename,
            "original_extension": f.original_extension,
            "detected_format": f.detected_format,
            "mime_type": f.mime_type,
            "detection_status": f.detection_status,
            "original_sha256": f.sha256,
            "deliverable_category": f.deliverable_category,
            "deliverable_name": f.deliverable_name,
            "required_format": f.required_format,
            "processing_status": f.processing_status,
            "outcome_tags": f.outcome_tags,
            "action_taken": f.action_taken,
            "reason": f.reason,
            "processed_path": f.processed_path,
            "processed_filename": f.processed_filename,
            "processed_format": f.processed_format,
            "processed_sha256": f.processed_sha256,
            "included_in_download": f.included_in_download,
        }
        if f.included_in_download and f.processed_path:
            included_entries.append(entry)
        else:
            omitted_entries.append(entry)

    return {
        "manifest_version": "1.0",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "stage": "stage1_format_validation_and_conversion",
        "note": (
            "Original submission files remain untouched in isolated original storage. "
            "Stages 2 (Naming & Image References) and 3 (AI Detection) are forthcoming."
        ),
        "submission": {
            "submission_id": submission.id,
            "competition_id": submission.competition_id,
            "competition_name": submission.competition_name,
            "original_filename": submission.original_filename,
            "upload_mode": submission.upload_mode,
            "status": submission.status,
            "uploaded_at": submission.uploaded_at.isoformat() if submission.uploaded_at else None,
            "completed_at": submission.completed_at.isoformat() if submission.completed_at else None,
            "total_files": submission.total_files,
            "compliant_files": submission.compliant_files,
            "converted_files": submission.converted_files,
            "failed_conversions": submission.failed_conversions,
            "unspecified_files": submission.unspecified_files,
            "manual_review_files": submission.manual_review_files,
            "ignored_os_files": submission.ignored_os_files,
        },
        "summary": {
            "included_file_count": len(included_entries),
            "omitted_file_count": len(omitted_entries),
        },
        "included_files": included_entries,
        "omitted_or_failed_files": omitted_entries,
    }


def write_processed_download_archive(
    *,
    submission: Submission,
    files: list[SubmissionFile],
    storage: StorageManager,
) -> Path:
    """
    Create the processed Stage 1 downloadable ZIP archive under `storage/reports/{id}/`,
    containing only successfully processed and preserved files in their directory structure
    plus `stage1_processing_manifest.json` documenting all conversions and any omissions/failures.
    """
    stage1_dir = storage.submission_stage1_dir(submission.id)
    reports_dir = storage.submission_reports_dir(submission.id)
    reports_dir.mkdir(parents=True, exist_ok=True)

    manifest_data = build_stage1_manifest(submission, files)
    manifest_json = json.dumps(manifest_data, indent=2)
    (reports_dir / MANIFEST_FILENAME).write_text(manifest_json, encoding="utf-8")

    archive_path = reports_dir / f"{submission.id}_stage1_processed.zip"
    with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(MANIFEST_FILENAME, manifest_json)
        added_arcnames: set[str] = {MANIFEST_FILENAME}
        for file_rec in files:
            if not file_rec.included_in_download or not file_rec.processed_path:
                continue
            disk_path = storage.safe_resolve_under(stage1_dir, file_rec.processed_path)
            if not disk_path.is_file():
                continue
            arcname = file_rec.processed_path
            if arcname in added_arcnames:
                continue
            zf.write(disk_path, arcname=arcname)
            added_arcnames.add(arcname)

    return archive_path
