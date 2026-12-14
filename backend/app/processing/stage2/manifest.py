from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any
import zipfile

from app.core.storage import StorageManager
from app.models.stage2 import (
    ExtractedImage,
    FileRenameOperation,
    ImageSourceCandidate,
    ImageSourceSearchJob,
    Stage2Run,
)
from app.models.submission import Submission, SubmissionFile
from app.processing.stage1.manifest import (
    MANIFEST_FILENAME as STAGE1_MANIFEST_FILENAME,
    build_stage1_manifest,
)

STAGE2_MANIFEST_FILENAME = "stage2_processing_manifest.json"


def build_stage2_manifest(
    *,
    submission: Submission,
    files: list[SubmissionFile],
    stage2_run: Stage2Run,
    rename_ops: list[FileRenameOperation],
    extracted_images: list[ExtractedImage],
    search_jobs_by_image_id: dict[str, ImageSourceSearchJob],
    candidates_by_job_id: dict[str, list[ImageSourceCandidate]],
) -> dict[str, Any]:
    """
    Build the comprehensive Stage 1 + Stage 2 JSON audit manifest included in the
    final downloadable ZIP package.
    """
    files_by_id = {f.id: f for f in files}
    included_entries: list[dict[str, Any]] = []
    omitted_entries: list[dict[str, Any]] = []

    for ren in rename_ops:
        sf = files_by_id.get(ren.file_id)
        entry = {
            "file_id": ren.file_id,
            "original_path": ren.original_path,
            "original_filename": ren.original_filename,
            "stage1_path": ren.stage1_path,
            "stage1_filename": ren.stage1_filename,
            "final_path": ren.final_path,
            "final_filename": ren.final_filename,
            "competition_id": ren.competition_id,
            "event_code": ren.event_code,
            "iit_code": ren.iit_code,
            "is_temporary_iit_code": ren.is_temporary_iit_code,
            "iit_code_label": "TEMPORARY" if ren.is_temporary_iit_code else "CONFIRMED",
            "expected_prefix": ren.expected_prefix,
            "was_already_compliant": ren.was_already_compliant,
            "rename_occurred": ren.rename_occurred,
            "rename_status": ren.status,
            "compliance_issue": ren.compliance_issue,
            "collision_detected": ren.collision_detected,
            "collision_resolution": ren.collision_resolution,
            "reason": ren.reason,
            "error_message": ren.error_message,
            "source_sha256": ren.source_sha256,
            "final_sha256": ren.final_sha256,
            "detected_format": sf.detected_format if sf else None,
            "stage1_processing_status": sf.processing_status if sf else None,
            "included_in_download": ren.included_in_download,
        }
        if ren.included_in_download and ren.final_path:
            included_entries.append(entry)
        else:
            omitted_entries.append(entry)

    image_entries: list[dict[str, Any]] = []
    for img in extracted_images:
        job = search_jobs_by_image_id.get(img.id)
        cands = candidates_by_job_id.get(job.id, []) if job else []
        primary_sources = [
            {
                "rank": c.rank,
                "source_page_url": c.source_page_url,
                "matched_image_url": c.matched_image_url,
                "matching_image_urls": list(
                    (c.evidence_json or {}).get("matching_images")
                    or ([c.matched_image_url] if c.matched_image_url else [])
                ),
                "page_title": c.page_title,
                "domain": c.domain,
                "match_type": c.match_type,
                "similarity_score": (
                    None
                    if (job and job.search_provider == "copyseeker")
                    or (c.evidence_json or {}).get("confidence_applicable") is False
                    else c.similarity_score
                ),
                "confidence_classification": c.confidence_classification,
                "meets_threshold": c.meets_threshold,
            }
            for c in cands
            if c.is_primary_result
        ]
        image_entries.append(
            {
                "extracted_image_id": img.id,
                "parent_file_id": img.parent_file_id,
                "parent_original_path": img.parent_original_path,
                "parent_final_path": img.parent_final_path,
                "image_location": img.image_location,
                "extraction_method": img.extraction_method,
                "is_standalone": img.is_standalone,
                "assessable": img.assessable,
                "not_assessable_reason": img.not_assessable_reason,
                "filtered_out": img.filtered_out,
                "filter_reason": img.filter_reason,
                "dimensions": (
                    {"width": img.width, "height": img.height}
                    if img.width and img.height
                    else None
                ),
                "image_format": img.image_format,
                "sha256": img.sha256,
                "perceptual_hash": img.perceptual_hash,
                "is_exact_duplicate": img.is_exact_duplicate,
                "duplicate_of_image_id": img.duplicate_of_image_id,
                "near_duplicate_of_image_id": img.near_duplicate_of_image_id,
                "near_duplicate_hamming_distance": img.near_duplicate_hamming_distance,
                "search_provider": job.search_provider if job else stage2_run.search_provider,
                "search_status": job.search_status if job else "pending",
                "confidence_classification": (
                    job.top_match_classification if job else "no_reliable_match"
                ),
                "meets_threshold": job.meets_threshold if job else False,
                "summary_message": job.summary_message if job else "",
                "primary_source_matches": primary_sources,
                "total_candidates_audited": job.total_candidates_returned if job else 0,
                "error_details": job.error_details if job else None,
            }
        )

    return {
        "manifest_version": "2.0",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "stage": "stage2_naming_and_image_source_discovery",
        "note": (
            "Original submission files remain unmodified in isolated original storage. "
            "All deliverable files in this archive use standardized Stage 2 filenames. "
            "Stage 3 (AI Detection) is forthcoming."
        ),
        "submission": {
            "submission_id": submission.id,
            "competition_id": submission.competition_id,
            "competition_name": submission.competition_name,
            "original_filename": submission.original_filename,
            "upload_mode": submission.upload_mode,
            "stage1_status": submission.status,
            "stage2_run_id": stage2_run.id,
            "stage2_status": stage2_run.status,
            "uploaded_at": submission.uploaded_at.isoformat() if submission.uploaded_at else None,
            "stage2_completed_at": (
                stage2_run.completed_at.isoformat() if stage2_run.completed_at else None
            ),
        },
        "naming_convention": {
            "pattern": "<IIT_CODE>_<EVENT_CODE>_<ORIGINAL_FILENAME>",
            "competition_id": stage2_run.competition_id,
            "event_code": stage2_run.event_code,
            "iit_code": stage2_run.iit_code,
            "is_temporary_iit_code": stage2_run.is_temporary_iit_code,
            "iit_code_label": "TEMPORARY" if stage2_run.is_temporary_iit_code else "CONFIRMED",
            "iit_code_source": stage2_run.iit_code_source,
            "iit_code_note": stage2_run.iit_code_note,
            "summary": {
                "total_files_inspected": stage2_run.total_files_inspected,
                "already_compliant_files": stage2_run.already_compliant_files,
                "renamed_files": stage2_run.renamed_files,
                "failed_renames": stage2_run.failed_renames,
                "collision_count": stage2_run.collision_count,
                "skipped_files": stage2_run.skipped_files,
                "included_file_count": len(included_entries),
                "omitted_file_count": len(omitted_entries),
            },
        },
        "path_mapping": [
            {
                "file_id": item["file_id"],
                "original_path": item["original_path"],
                "stage1_path": item["stage1_path"],
                "final_path": item["final_path"],
            }
            for item in included_entries
        ],
        "included_files": included_entries,
        "omitted_or_failed_files": omitted_entries,
        "image_source_discovery": {
            "search_provider": stage2_run.search_provider,
            "provider_configured": stage2_run.provider_configured,
            "provider_status_message": stage2_run.provider_status_message,
            "summary": {
                "total_images_discovered": stage2_run.total_images_discovered,
                "assessable_images": stage2_run.assessable_images,
                "unique_images_count": stage2_run.unique_images_count,
                "duplicate_images_count": stage2_run.duplicate_images_count,
                "near_duplicate_images_count": stage2_run.near_duplicate_images_count,
                "filtered_out_images_count": stage2_run.filtered_out_images_count,
                "images_not_assessable": stage2_run.images_not_assessable,
                "images_analysed": stage2_run.images_analysed,
                "images_with_high_confidence_match": stage2_run.images_with_high_confidence_match,
                "images_no_reliable_match": stage2_run.images_no_reliable_match,
                "provider_error_count": stage2_run.provider_error_count,
            },
            "images": image_entries,
        },
    }


def write_stage2_download_archive(
    *,
    submission: Submission,
    files: list[SubmissionFile],
    stage2_run: Stage2Run,
    rename_ops: list[FileRenameOperation],
    extracted_images: list[ExtractedImage],
    search_jobs_by_image_id: dict[str, ImageSourceSearchJob],
    candidates_by_job_id: dict[str, list[ImageSourceCandidate]],
    storage: StorageManager,
) -> Path:
    """
    Write the Stage 2 downloadable ZIP package containing:
    - All standardized, renamed files from `storage/processed/{id}/stage2/` in their original directories
    - `stage2_processing_manifest.json` (complete Stage 1 + Stage 2 naming & image source audit)
    - `stage1_processing_manifest.json` (preserved Stage 1 audit manifest)
    """
    stage2_dir = storage.submission_stage2_dir(submission.id)
    reports_dir = storage.submission_reports_dir(submission.id)
    reports_dir.mkdir(parents=True, exist_ok=True)

    stage2_manifest = build_stage2_manifest(
        submission=submission,
        files=files,
        stage2_run=stage2_run,
        rename_ops=rename_ops,
        extracted_images=extracted_images,
        search_jobs_by_image_id=search_jobs_by_image_id,
        candidates_by_job_id=candidates_by_job_id,
    )
    stage2_json = json.dumps(stage2_manifest, indent=2)
    (reports_dir / STAGE2_MANIFEST_FILENAME).write_text(stage2_json, encoding="utf-8")

    stage1_manifest_path = reports_dir / STAGE1_MANIFEST_FILENAME
    if stage1_manifest_path.is_file():
        stage1_json = stage1_manifest_path.read_text(encoding="utf-8")
    else:
        stage1_json = json.dumps(build_stage1_manifest(submission, files), indent=2)
        stage1_manifest_path.write_text(stage1_json, encoding="utf-8")

    archive_path = reports_dir / f"{submission.id}_stage2_processed.zip"
    with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(STAGE2_MANIFEST_FILENAME, stage2_json)
        zf.writestr(STAGE1_MANIFEST_FILENAME, stage1_json)
        added_arcnames: set[str] = {STAGE2_MANIFEST_FILENAME, STAGE1_MANIFEST_FILENAME}

        for ren in rename_ops:
            if not ren.included_in_download or not ren.final_path:
                continue
            disk_path = storage.safe_resolve_under(stage2_dir, ren.final_path)
            if not disk_path.is_file():
                continue
            arcname = ren.final_path
            if arcname in added_arcnames:
                continue
            zf.write(disk_path, arcname=arcname)
            added_arcnames.add(arcname)

    return archive_path
