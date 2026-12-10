from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.core.config import Settings, get_settings
from app.core.storage import StorageManager
from app.processing.image_extraction.deduplication import deduplicate_images
from app.processing.image_extraction.documents import (
    extract_docx_images,
    extract_odt_images,
    extract_pdf_images,
    extract_pptx_images,
)
from app.processing.image_extraction.filters import ImageFilterConfig
from app.processing.image_extraction.models import ExtractedImageCandidate
from app.processing.image_extraction.project_files import (
    UNSUPPORTED_PROJECT_FORMATS,
    extract_ai_images,
    extract_blend_images,
    extract_kra_images,
    extract_psd_images,
    make_unsupported_project_notice,
)
from app.processing.image_extraction.standalone import (
    STANDALONE_RASTER_FORMATS,
    extract_standalone_image,
)
from app.processing.inspection.file_inspector import VIDEO_AUDIO_VALIDATED_FORMATS


@dataclass(frozen=True)
class ExtractionFileInput:
    """File descriptor entering the Stage 2 image extraction pipeline."""

    file_id: str
    original_path: str
    final_path: str | None
    disk_path: Path | None
    detected_format: str
    file_category: str
    is_corrupted: bool = False
    corrupted_reason: str | None = None


@dataclass
class ImageExtractionResult:
    """Aggregated output of extracting & deduplicating images for a submission."""

    candidates: list[ExtractedImageCandidate] = field(default_factory=list)
    total_images_discovered: int = 0
    assessable_images: int = 0
    unique_images_count: int = 0
    duplicate_images_count: int = 0
    near_duplicate_images_count: int = 0
    filtered_out_images_count: int = 0
    images_not_assessable: int = 0
    skipped_video_files: list[str] = field(default_factory=list)
    filter_criteria: dict[str, Any] = field(default_factory=dict)


class ImageExtractionPipeline:
    """
    Modular Stage 2 image extraction pipeline:
    - Standalone images (JPEG, PNG, WebP, BMP, TIFF, GIF, HEIF, AVIF)
    - Embedded document images (PDF, DOCX, PPTX, ODT)
    - Safe read-only design/project adapters (PSD, BLEND, KRA, AI PDF-stream)
    - Explicit non-assessable recording for corrupted or unsupported project files
    - Configurable icon/UI/video-frame filtering
    - SHA-256 exact deduplication & 64-bit dHash near-duplicate detection
    """

    def __init__(
        self,
        *,
        storage: StorageManager,
        settings: Settings | None = None,
        filter_config: ImageFilterConfig | None = None,
    ) -> None:
        self.storage = storage
        self.settings = settings or get_settings()
        self.filter_config = filter_config or ImageFilterConfig.from_settings(self.settings)

    def extract_for_submission(
        self,
        *,
        submission_id: str,
        files: list[ExtractionFileInput],
    ) -> ImageExtractionResult:
        images_dir = self.storage.submission_stage2_images_dir(submission_id)
        images_dir.mkdir(parents=True, exist_ok=True)

        all_candidates: list[ExtractedImageCandidate] = []
        skipped_videos: list[str] = []

        for idx, finput in enumerate(files, start=1):
            key_prefix = f"f{idx}_{finput.file_id}"
            fmt = (finput.detected_format or "unknown").lower()

            # Corrupted image / document / project files -> explicitly record as not assessable
            if finput.is_corrupted or fmt == "corrupted":
                if finput.file_category in ("image", "document", "source_design", "model_3d"):
                    all_candidates.append(
                        ExtractedImageCandidate(
                            temp_key=f"{key_prefix}:corrupted",
                            parent_file_id=finput.file_id,
                            parent_original_path=finput.original_path,
                            parent_final_path=finput.final_path,
                            image_location="file (corrupted)",
                            extraction_method="corrupted_file",
                            is_standalone=(finput.file_category == "image"),
                            assessable=False,
                            not_assessable_reason=(
                                finput.corrupted_reason
                                or "File was flagged as corrupted during Stage 1 inspection and cannot be extracted."
                            ),
                            image_format=fmt,
                        )
                    )
                continue

            if not finput.disk_path or not finput.disk_path.is_file():
                continue

            # Skip video/audio files by default (never treat video frames as independent targets)
            if fmt in VIDEO_AUDIO_VALIDATED_FORMATS or finput.file_category in ("video", "audio"):
                if not self.filter_config.extract_video_frames:
                    skipped_videos.append(finput.original_path)
                    continue

            extracted: list[ExtractedImageCandidate] = []

            if fmt in STANDALONE_RASTER_FORMATS or fmt == "svg":
                extracted = extract_standalone_image(
                    file_path=finput.disk_path,
                    detected_format=fmt,
                    parent_file_id=finput.file_id,
                    parent_original_path=finput.original_path,
                    parent_final_path=finput.final_path,
                    key_prefix=key_prefix,
                )
            elif fmt == "pdf":
                extracted = extract_pdf_images(
                    file_path=finput.disk_path,
                    parent_file_id=finput.file_id,
                    parent_original_path=finput.original_path,
                    parent_final_path=finput.final_path,
                    key_prefix=key_prefix,
                    max_images=self.filter_config.max_images_per_file,
                )
            elif fmt == "docx":
                extracted = extract_docx_images(
                    file_path=finput.disk_path,
                    parent_file_id=finput.file_id,
                    parent_original_path=finput.original_path,
                    parent_final_path=finput.final_path,
                    key_prefix=key_prefix,
                    max_images=self.filter_config.max_images_per_file,
                )
            elif fmt == "pptx":
                extracted = extract_pptx_images(
                    file_path=finput.disk_path,
                    parent_file_id=finput.file_id,
                    parent_original_path=finput.original_path,
                    parent_final_path=finput.final_path,
                    key_prefix=key_prefix,
                    max_images=self.filter_config.max_images_per_file,
                )
            elif fmt == "odt":
                extracted = extract_odt_images(
                    file_path=finput.disk_path,
                    parent_file_id=finput.file_id,
                    parent_original_path=finput.original_path,
                    parent_final_path=finput.final_path,
                    key_prefix=key_prefix,
                    max_images=self.filter_config.max_images_per_file,
                )
            elif fmt == "psd":
                extracted = extract_psd_images(
                    file_path=finput.disk_path,
                    parent_file_id=finput.file_id,
                    parent_original_path=finput.original_path,
                    parent_final_path=finput.final_path,
                    key_prefix=key_prefix,
                    max_images=self.filter_config.max_images_per_file,
                )
            elif fmt == "blend":
                extracted = extract_blend_images(
                    file_path=finput.disk_path,
                    parent_file_id=finput.file_id,
                    parent_original_path=finput.original_path,
                    parent_final_path=finput.final_path,
                    key_prefix=key_prefix,
                    max_images=self.filter_config.max_images_per_file,
                )
            elif fmt == "kra":
                extracted = extract_kra_images(
                    file_path=finput.disk_path,
                    parent_file_id=finput.file_id,
                    parent_original_path=finput.original_path,
                    parent_final_path=finput.final_path,
                    key_prefix=key_prefix,
                )
            elif fmt == "ai":
                extracted = extract_ai_images(
                    file_path=finput.disk_path,
                    parent_file_id=finput.file_id,
                    parent_original_path=finput.original_path,
                    parent_final_path=finput.final_path,
                    key_prefix=key_prefix,
                    max_images=self.filter_config.max_images_per_file,
                )
            elif fmt in UNSUPPORTED_PROJECT_FORMATS or finput.file_category in (
                "source_design",
                "model_3d",
            ):
                extracted = [
                    make_unsupported_project_notice(
                        detected_format=fmt,
                        parent_file_id=finput.file_id,
                        parent_original_path=finput.original_path,
                        parent_final_path=finput.final_path,
                        key_prefix=key_prefix,
                    )
                ]

            for cand in extracted:
                if cand.assessable:
                    should_filter, reason = self.filter_config.evaluate(
                        width=cand.width,
                        height=cand.height,
                        image_location=cand.image_location,
                        is_standalone=cand.is_standalone,
                    )
                    if should_filter:
                        cand.filtered_out = True
                        cand.filter_reason = reason
                all_candidates.append(cand)

        # Deduplicate exact & near-duplicate assessable images
        dedup_stats = deduplicate_images(
            all_candidates,
            near_duplicate_hamming_threshold=self.settings.image_near_duplicate_hamming_threshold,
        )

        # Persist extracted raster assets & UI thumbnails to isolated stage2_images dir
        for idx, cand in enumerate(all_candidates, start=1):
            if cand.raw_bytes:
                ext = f".{cand.image_format}" if cand.image_format else ".bin"
                safe_stem = f"img_{idx:04d}_{(cand.sha256 or 'na')[:10]}"
                img_file = images_dir / f"{safe_stem}{ext}"
                img_file.write_bytes(cand.raw_bytes)
                cand.extracted_storage_path = img_file.relative_to(self.storage.root).as_posix()
                cand.raw_bytes = None  # Free memory once written to disk

            if cand.thumbnail_bytes:
                safe_stem = f"thumb_{idx:04d}_{(cand.sha256 or 'na')[:10]}"
                thumb_file = images_dir / f"{safe_stem}.jpg"
                thumb_file.write_bytes(cand.thumbnail_bytes)
                cand.thumbnail_storage_path = thumb_file.relative_to(self.storage.root).as_posix()
                cand.thumbnail_bytes = None

        assessable_count = sum(1 for c in all_candidates if c.assessable and not c.filtered_out)
        filtered_count = sum(1 for c in all_candidates if c.filtered_out)
        not_assessable_count = sum(1 for c in all_candidates if not c.assessable)

        return ImageExtractionResult(
            candidates=all_candidates,
            total_images_discovered=len(all_candidates),
            assessable_images=assessable_count,
            unique_images_count=dedup_stats["unique_images_count"],
            duplicate_images_count=dedup_stats["duplicate_images_count"],
            near_duplicate_images_count=dedup_stats["near_duplicate_images_count"],
            filtered_out_images_count=filtered_count,
            images_not_assessable=not_assessable_count,
            skipped_video_files=skipped_videos,
            filter_criteria={
                "min_width": self.filter_config.min_width,
                "min_height": self.filter_config.min_height,
                "min_area": self.filter_config.min_area,
                "max_aspect_ratio": self.filter_config.max_aspect_ratio,
                "max_images_per_file": self.filter_config.max_images_per_file,
                "extract_video_frames": self.filter_config.extract_video_frames,
                "near_duplicate_hamming_threshold": self.settings.image_near_duplicate_hamming_threshold,
            },
        )
