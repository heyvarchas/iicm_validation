from pathlib import Path, PurePosixPath
import re
from typing import Any

from pypdf import PdfReader
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.storage import StorageManager
from app.models.stage2 import (
    ExtractedImage,
    FileRenameOperation,
    ImageSearchStatus,
    ImageSourceCandidate,
    ImageSourceSearchJob,
    Stage2Run,
    Stage2Status,
)
from app.models.stage5 import (
    AIAssessmentEvidence,
    AIAssessmentMetric,
    AIAssessmentRun,
    Stage5Run,
    Stage5RunStatus,
)
from app.models.submission import (
    DetectionStatus,
    FileOperation,
    FileProcessingOutcome,
    Submission,
    SubmissionFile,
    SubmissionStatus,
    UploadMode,
)
from app.processing.compliance.base import (
    EvaluationContext,
    FileEvidenceSummary,
    OrganizerEvidenceContext,
    UNSUPPORTED_PROPRIETARY_3D_EXTENSIONS,
)
from app.processing.evidence.service import get_submission_organizer_evidence_bundle
from app.processing.naming_convention.config import NamingConventionConfig
from app.rules.models import CompetitionConfig

_RAW_DIR_TOKENS = ("raw", "source", "sources", "src", "project", "editable", "working")


def _is_in_raw_subfolder(relative_path: str) -> bool:
    posix = PurePosixPath(relative_path.replace("\\", "/"))
    dir_parts = [p.lower() for p in posix.parts[:-1]]
    return any(any(tok in part for tok in _RAW_DIR_TOKENS) for part in dir_parts)


def _extract_pdf_word_count_from_disk(pdf_path: Path) -> tuple[int | None, int | None]:
    """Read-only PDF word & page count extraction for write-up word limit verification."""
    try:
        reader = PdfReader(str(pdf_path))
        page_count = len(reader.pages)
        texts: list[str] = []
        for page in reader.pages[:25]:
            txt = page.extract_text() or ""
            if txt.strip():
                texts.append(txt)
        full_text = " ".join(texts).strip()
        words = re.findall(r"[A-Za-z0-9]+(?:['’-][A-Za-z0-9]+)*", full_text)
        return len(words), page_count
    except Exception:
        return None, None


def _resolve_readable_file_path(
    storage: StorageManager | None,
    submission_id: str,
    sf: SubmissionFile,
    rename_op: FileRenameOperation | None,
) -> Path | None:
    if storage is None:
        return None
    try:
        if rename_op and rename_op.final_path:
            cand = storage.safe_resolve_under(
                storage.submission_stage2_dir(submission_id), rename_op.final_path
            )
            if cand.is_file():
                return cand
        if sf.processed_path:
            cand = storage.safe_resolve_under(
                storage.submission_stage1_dir(submission_id), sf.processed_path
            )
            if cand.is_file():
                return cand
        orig_cand = storage.safe_resolve_under(
            storage.submission_original_dir(submission_id), sf.original_path
        )
        if orig_cand.is_file():
            return orig_cand
    except Exception:
        return None
    return None


def build_evaluation_context(
    db: Session,
    submission: Submission,
    competition: CompetitionConfig,
    *,
    storage: StorageManager | None = None,
    settings: Settings | None = None,
) -> EvaluationContext:
    """
    Assemble a unified, read-only EvaluationContext from Stage 1, Stage 2, and Stage 5
    database artefacts without duplicating rulebook definitions or mutating any files.
    """
    cfg = settings or get_settings()
    naming_cfg = NamingConventionConfig(cfg)

    stage1_available = submission.status in (
        SubmissionStatus.COMPLETED.value,
        SubmissionStatus.COMPLETED_WITH_WARNINGS.value,
    )

    latest_stage2 = db.scalars(
        select(Stage2Run)
        .where(Stage2Run.submission_id == submission.id)
        .order_by(Stage2Run.run_number.desc())
        .limit(1)
    ).first()
    stage2_available = bool(
        latest_stage2
        and latest_stage2.status
        in (
            Stage2Status.COMPLETED.value,
            Stage2Status.COMPLETED_WITH_WARNINGS.value,
        )
    )

    latest_stage5 = db.scalars(
        select(Stage5Run)
        .where(Stage5Run.submission_id == submission.id)
        .order_by(Stage5Run.run_number.desc())
        .limit(1)
    ).first()
    stage5_available = bool(
        latest_stage5
        and latest_stage5.status
        in (
            Stage5RunStatus.COMPLETED.value,
            Stage5RunStatus.COMPLETED_WITH_WARNINGS.value,
        )
    )

    partial_warnings: list[str] = []
    if not stage1_available:
        partial_warnings.append(
            f"Stage 1 status is '{submission.status}'; file-format and deliverable evidence may be incomplete."
        )
    if latest_stage2 is None:
        partial_warnings.append(
            "Stage 2 (naming convention and image-source discovery) has not completed; "
            "naming and reverse-image-search rules will note missing Stage 2 evidence."
        )
    elif latest_stage2.status == Stage2Status.FAILED.value:
        partial_warnings.append(
            f"Stage 2 failed ({latest_stage2.error_message or 'unknown error'}); "
            "naming and image-source discovery evidence is unavailable."
        )
    elif latest_stage2.status == Stage2Status.COMPLETED_WITH_WARNINGS.value:
        partial_warnings.append(
            "Stage 2 completed with warnings (e.g., partial rename issues or reverse-image-search limitations)."
        )

    if latest_stage2 and not latest_stage2.provider_configured:
        partial_warnings.append(
            "Reverse-image-search provider was not configured during Stage 2; "
            "external image-source checks cannot be automated."
        )

    if latest_stage5 is None:
        partial_warnings.append(
            "Stage 5 (multimodal AI-generation assessment) has not completed; "
            "AI-policy rules cannot cite automated forensic indicators."
        )
    elif latest_stage5.status == Stage5RunStatus.FAILED.value:
        partial_warnings.append(
            f"Stage 5 failed ({latest_stage5.error_message or 'unknown error'}); "
            "AI-generation assessment evidence is unavailable."
        )
    elif latest_stage5.status == Stage5RunStatus.COMPLETED_WITH_WARNINGS.value:
        partial_warnings.append(
            "Stage 5 completed with warnings (some files were not assessable, failed assessment, or had insufficient evidence)."
        )

    # Resolve IIT code metadata without silently overwriting unresolved mappings
    meta = submission.metadata_json or {}
    existing_temp = (
        (meta.get("stage2_temporary_iit_code") or meta.get("temporary_iit_code"))
        if isinstance(meta, dict)
        else None
    )
    if latest_stage2:
        from app.processing.naming_convention.config import IITCodeAssignment

        iit_assignment = IITCodeAssignment(
            iit_code=latest_stage2.iit_code,
            is_temporary=bool(latest_stage2.is_temporary_iit_code),
            source=latest_stage2.iit_code_source,
            note=latest_stage2.iit_code_note or "",
        )
        event_code = latest_stage2.event_code
    else:
        iit_assignment = naming_cfg.resolve_iit_code(
            submission.competition_id,
            existing_temporary_code=str(existing_temp) if existing_temp else None,
        )
        event_code = naming_cfg.get_event_code(submission.competition_id)

    # Load all Stage 1 files and operations
    submission_files = list(
        db.scalars(
            select(SubmissionFile)
            .where(SubmissionFile.submission_id == submission.id)
            .order_by(SubmissionFile.original_path.asc())
        ).all()
    )
    all_ops = list(
        db.scalars(
            select(FileOperation)
            .where(FileOperation.submission_id == submission.id)
            .order_by(FileOperation.created_at.asc())
        ).all()
    )
    ops_by_file_id: dict[str, list[FileOperation]] = {}
    for op in all_ops:
        if op.file_id:
            ops_by_file_id.setdefault(op.file_id, []).append(op)

    # Load Stage 2 rename operations, extracted images, search jobs & candidates
    rename_ops_by_file_id: dict[str, FileRenameOperation] = {}
    images_by_file_id: dict[str, list[ExtractedImage]] = {}
    jobs_by_image_id: dict[str, ImageSourceSearchJob] = {}
    candidates_by_job_id: dict[str, list[ImageSourceCandidate]] = {}

    if latest_stage2 is not None:
        for rop in db.scalars(
            select(FileRenameOperation).where(
                FileRenameOperation.stage2_run_id == latest_stage2.id
            )
        ).all():
            rename_ops_by_file_id[rop.file_id] = rop

        ext_images = list(
            db.scalars(
                select(ExtractedImage).where(
                    ExtractedImage.stage2_run_id == latest_stage2.id
                )
            ).all()
        )
        for img in ext_images:
            images_by_file_id.setdefault(img.parent_file_id, []).append(img)

        search_jobs = list(
            db.scalars(
                select(ImageSourceSearchJob).where(
                    ImageSourceSearchJob.stage2_run_id == latest_stage2.id
                )
            ).all()
        )
        job_ids = [j.id for j in search_jobs]
        for j in search_jobs:
            jobs_by_image_id[j.extracted_image_id] = j

        if job_ids:
            for cand in db.scalars(
                select(ImageSourceCandidate)
                .where(ImageSourceCandidate.search_job_id.in_(job_ids))
                .order_by(ImageSourceCandidate.rank.asc())
            ).all():
                candidates_by_job_id.setdefault(cand.search_job_id, []).append(cand)

    # Load Stage 5 file assessments, metrics & evidence
    ai_runs_by_file_id: dict[str, AIAssessmentRun] = {}
    ai_metrics_by_run_id: dict[str, list[AIAssessmentMetric]] = {}
    ai_evidence_by_run_id: dict[str, list[AIAssessmentEvidence]] = {}

    if latest_stage5 is not None:
        ai_runs = list(
            db.scalars(
                select(AIAssessmentRun).where(
                    AIAssessmentRun.stage5_run_id == latest_stage5.id
                )
            ).all()
        )
        run_ids = [r.id for r in ai_runs]
        for r in ai_runs:
            ai_runs_by_file_id[r.file_id] = r

        if run_ids:
            for m in db.scalars(
                select(AIAssessmentMetric)
                .where(AIAssessmentMetric.assessment_run_id.in_(run_ids))
                .order_by(AIAssessmentMetric.created_at.asc())
            ).all():
                ai_metrics_by_run_id.setdefault(m.assessment_run_id, []).append(m)

            for ev in db.scalars(
                select(AIAssessmentEvidence)
                .where(AIAssessmentEvidence.assessment_run_id.in_(run_ids))
                .order_by(AIAssessmentEvidence.created_at.asc())
            ).all():
                ai_evidence_by_run_id.setdefault(ev.assessment_run_id, []).append(ev)

    max_primary_per_image = int(cfg.reverse_image_search_max_primary_matches)
    file_summaries: list[FileEvidenceSummary] = []
    files_by_id: dict[str, FileEvidenceSummary] = {}
    resolved_disk_paths: dict[str, Path] = {}
    has_raw_subfolder = False

    for sf in submission_files:
        rop = rename_ops_by_file_id.get(sf.id)
        ext_imgs = images_by_file_id.get(sf.id, [])
        jobs: list[ImageSourceSearchJob] = []
        hi_matches: list[tuple[ExtractedImage, ImageSourceSearchJob, ImageSourceCandidate]] = []
        all_cands: list[tuple[ExtractedImage, ImageSourceSearchJob, ImageSourceCandidate]] = []

        for img in ext_imgs:
            job = jobs_by_image_id.get(img.id)
            if job is not None:
                jobs.append(job)
                primary_for_img = 0
                for cand in candidates_by_job_id.get(job.id, []):
                    all_cands.append((img, job, cand))
                    if cand.is_primary_result and primary_for_img < max_primary_per_image:
                        hi_matches.append((img, job, cand))
                        primary_for_img += 1

        ai_run = ai_runs_by_file_id.get(sf.id)
        ai_metrics = ai_metrics_by_run_id.get(ai_run.id, []) if ai_run else []
        ai_evidence = ai_evidence_by_run_id.get(ai_run.id, []) if ai_run else []

        final_filename = (
            (rop.final_filename if rop and rop.final_filename else None)
            or sf.processed_filename
            or sf.original_filename
        )
        final_ext = PurePosixPath(final_filename).suffix.lower() or sf.original_extension.lower()
        effective_format = (sf.processed_format or sf.detected_format or "").lower()
        tags = set(sf.outcome_tags or [])
        was_converted = (
            sf.processing_status == FileProcessingOutcome.CONVERSION_SUCCESSFUL.value
            or FileProcessingOutcome.CONVERSION_SUCCESSFUL.value in tags
        )
        conversion_failed = (
            sf.processing_status == FileProcessingOutcome.CONVERSION_FAILED.value
            or FileProcessingOutcome.CONVERSION_FAILED.value in tags
        )
        is_corrupted = sf.detection_status == DetectionStatus.CORRUPTED.value
        in_raw = _is_in_raw_subfolder(sf.original_path)
        if in_raw:
            has_raw_subfolder = True

        sf_meta: dict[str, Any] = sf.metadata_json if isinstance(sf.metadata_json, dict) else {}
        ai_meta: dict[str, Any] = (
            ai_run.metadata_json if ai_run and isinstance(ai_run.metadata_json, dict) else {}
        )

        disk_path = _resolve_readable_file_path(storage, submission.id, sf, rop)
        if disk_path is not None:
            resolved_disk_paths[sf.id] = disk_path

        # PDF word count & page count (Stage 5 metrics/metadata first, then read-only pypdf fallback)
        pdf_word_count: int | None = None
        pdf_page_count: int | None = sf_meta.get("page_count")
        if effective_format == "pdf" or final_ext == ".pdf" or sf.original_extension.lower() == ".pdf":
            if isinstance(ai_meta.get("word_count"), int):
                pdf_word_count = ai_meta["word_count"]
            elif isinstance(sf_meta.get("word_count"), int):
                pdf_word_count = sf_meta["word_count"]
            else:
                for m in ai_metrics:
                    if m.metric_name in (
                        "linguistic_analysis_status",
                        "linguistic_stylometric_observations",
                    ):
                        details = m.details_json or {}
                        if isinstance(details.get("word_count"), int):
                            pdf_word_count = details["word_count"]
                            break
                        if m.metric_unit == "words" and m.metric_value_num is not None:
                            pdf_word_count = int(m.metric_value_num)
                            break
            if pdf_word_count is None and disk_path is not None and not is_corrupted:
                wc, pc = _extract_pdf_word_count_from_disk(disk_path)
                if wc is not None:
                    pdf_word_count = wc
                if pdf_page_count is None and pc is not None:
                    pdf_page_count = pc

        # Video duration & audio stream info
        video_duration: float | None = None
        video_audio_streams: int | None = None
        for src in (sf_meta, ai_meta):
            if video_duration is None and src.get("duration_seconds") is not None:
                try:
                    video_duration = float(src["duration_seconds"])
                except (TypeError, ValueError):
                    pass
            if video_audio_streams is None and src.get("audio_stream_count") is not None:
                try:
                    video_audio_streams = int(src["audio_stream_count"])
                except (TypeError, ValueError):
                    pass

        # PSD structural metadata (text layers, Photoshop version tags, layer count)
        psd_layer_count: int | None = None
        psd_text_layer_count: int | None = None
        psd_software_tags: list[str] = []
        psd_is_psb = False
        if effective_format in ("psd", "psb") or sf.original_extension.lower() in (".psd", ".psb"):
            if isinstance(ai_meta.get("layer_count"), int):
                psd_layer_count = ai_meta["layer_count"]
            if isinstance(ai_meta.get("text_layer_count"), int):
                psd_text_layer_count = ai_meta["text_layer_count"]
            if isinstance(ai_meta.get("software_tags"), list):
                psd_software_tags = [str(t) for t in ai_meta["software_tags"] if t]
            psd_is_psb = bool(ai_meta.get("is_psb")) or sf.original_extension.lower() == ".psb"
            # Also check sf_meta and Stage 5 metrics for PSD metadata
            if not psd_software_tags and isinstance(sf_meta.get("software_tags"), list):
                psd_software_tags = [str(t) for t in sf_meta["software_tags"] if t]
            if psd_text_layer_count is None and isinstance(sf_meta.get("text_layer_count"), int):
                psd_text_layer_count = sf_meta["text_layer_count"]
            for m in ai_metrics:
                d = m.details_json or {}
                if psd_layer_count is None and isinstance(d.get("layer_count"), int):
                    psd_layer_count = d["layer_count"]
                if psd_text_layer_count is None and isinstance(d.get("text_layer_count"), int):
                    psd_text_layer_count = d["text_layer_count"]
                if not psd_software_tags and isinstance(d.get("software_tags"), list):
                    psd_software_tags = [str(t) for t in d["software_tags"] if t]

        # 3D structural metadata
        three_d_unsupported = (
            sf.original_extension.lower() in UNSUPPORTED_PROPRIETARY_3D_EXTENSIONS
            or effective_format in {"zpr", "ztl", "c4d", "ma", "mb", "nom"}
        )
        three_d_geo: dict[str, Any] = {}
        if sf.file_category == "model_3d" or three_d_unsupported:
            for k in (
                "blender_version",
                "mesh_count",
                "object_count",
                "vertex_count",
                "face_count",
                "modifier_count",
                "material_count",
                "packed_image_count",
            ):
                if k in ai_meta:
                    three_d_geo[k] = ai_meta[k]
                elif k in sf_meta:
                    three_d_geo[k] = sf_meta[k]

        summary = FileEvidenceSummary(
            file=sf,
            rename_op=rop,
            extracted_images=ext_imgs,
            search_jobs=jobs,
            high_confidence_matches=hi_matches,
            all_candidates=all_cands,
            ai_run=ai_run,
            ai_metrics=ai_metrics,
            ai_evidence=ai_evidence,
            stage1_operations=ops_by_file_id.get(sf.id, []),
            final_filename=final_filename,
            final_extension=final_ext,
            effective_format=effective_format,
            is_corrupted=is_corrupted,
            was_converted=was_converted,
            conversion_failed=conversion_failed,
            pdf_word_count=pdf_word_count,
            pdf_page_count=pdf_page_count,
            video_duration_seconds=video_duration,
            video_audio_streams=video_audio_streams,
            psd_layer_count=psd_layer_count,
            psd_text_layer_count=psd_text_layer_count,
            psd_software_tags=psd_software_tags,
            psd_is_psb=psd_is_psb,
            three_d_is_unsupported_proprietary=three_d_unsupported,
            three_d_geometry_summary=three_d_geo,
            in_raw_subfolder=in_raw,
        )
        file_summaries.append(summary)
        files_by_id[sf.id] = summary

    uploaded_as_zip = (
        submission.upload_mode == UploadMode.ZIP.value
        or submission.original_filename.lower().endswith(".zip")
    )

    # Load competition-isolated Organizer Evidence (Itch 7) without mutating any files
    org_bundle = get_submission_organizer_evidence_bundle(
        db,
        submission=submission,
        storage=storage,
        settings=cfg,
    )
    organizer_ctx = OrganizerEvidenceContext(
        evidence_items=org_bundle["evidence_items"],
        timestamp_records=org_bundle["timestamp_records"],
        stock_pack_matches=org_bundle["stock_pack_matches"],
        base_animation_comparisons=org_bundle["base_animation_comparisons"],
        requirements_status=org_bundle["requirements_status"],
        missing_categories=org_bundle["missing_categories"],
        unmatched_competition_evidence_count=org_bundle["unmatched_competition_evidence_count"],
        unmatched_competition_timestamp_records_count=org_bundle[
            "unmatched_competition_timestamp_records_count"
        ],
    )

    unverified_linked = [
        e
        for e in organizer_ctx.evidence_items
        if e.verification_status not in ("verified", "rejected")
    ]
    if unverified_linked:
        partial_warnings.append(
            f"{len(unverified_linked)} linked organizer evidence item(s) are not yet verified "
            "by an evaluator and are not treated as confirmed facts."
        )
    if organizer_ctx.unmatched_competition_timestamp_records_count > 0:
        partial_warnings.append(
            f"{organizer_ctx.unmatched_competition_timestamp_records_count} organizer timestamp "
            f"record(s) for '{competition.display_name}' remain unmatched in the reconciliation queue."
        )

    return EvaluationContext(
        submission=submission,
        competition=competition,
        stage2_run=latest_stage2,
        stage5_run=latest_stage5,
        files=file_summaries,
        files_by_id=files_by_id,
        iit_assignment=iit_assignment,
        event_code=event_code,
        stage1_available=stage1_available,
        stage2_available=stage2_available,
        stage5_available=stage5_available,
        red_flag_threshold=float(cfg.compliance_ai_red_flag_threshold),
        partial_warnings=partial_warnings,
        has_raw_subfolder=has_raw_subfolder,
        uploaded_as_zip=uploaded_as_zip,
        storage=storage,
        resolved_disk_paths=resolved_disk_paths,
        organizer_evidence=organizer_ctx,
    )
