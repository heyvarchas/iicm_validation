from pathlib import Path

from app.processing.image_extraction.hashing import (
    decode_and_fingerprint_image,
    render_thumbnail_jpeg,
)
from app.processing.image_extraction.models import ExtractedImageCandidate

STANDALONE_RASTER_FORMATS = frozenset(
    {"jpeg", "png", "webp", "bmp", "tiff", "gif", "heif", "avif"}
)


def extract_standalone_image(
    *,
    file_path: Path,
    detected_format: str,
    parent_file_id: str,
    parent_original_path: str,
    parent_final_path: str | None,
    key_prefix: str,
) -> list[ExtractedImageCandidate]:
    """Extract and fingerprint a standalone raster image file."""
    if detected_format == "svg":
        return [
            ExtractedImageCandidate(
                temp_key=f"{key_prefix}:svg",
                parent_file_id=parent_file_id,
                parent_original_path=parent_original_path,
                parent_final_path=parent_final_path,
                image_location="standalone (SVG vector)",
                extraction_method="standalone_vector_unsupported",
                is_standalone=True,
                assessable=False,
                not_assessable_reason=(
                    "SVG is a vector XML graphic rather than a raster image; "
                    "direct raster reverse-image search is not performed without rasterisation."
                ),
                image_format="svg",
                mime_type="image/svg+xml",
            )
        ]

    try:
        raw_bytes = file_path.read_bytes()
        img, info = decode_and_fingerprint_image(raw_bytes)
        try:
            thumb_bytes = render_thumbnail_jpeg(img)
        finally:
            img.close()
    except Exception as exc:
        return [
            ExtractedImageCandidate(
                temp_key=f"{key_prefix}:corrupt",
                parent_file_id=parent_file_id,
                parent_original_path=parent_original_path,
                parent_final_path=parent_final_path,
                image_location="standalone",
                extraction_method="standalone_image",
                is_standalone=True,
                assessable=False,
                not_assessable_reason=(
                    f"Standalone image could not be decoded for source discovery: "
                    f"{exc.__class__.__name__}: {exc}"
                ),
                image_format=detected_format,
            )
        ]

    return [
        ExtractedImageCandidate(
            temp_key=f"{key_prefix}:0",
            parent_file_id=parent_file_id,
            parent_original_path=parent_original_path,
            parent_final_path=parent_final_path,
            image_location="standalone",
            extraction_method="standalone_image",
            is_standalone=True,
            assessable=True,
            width=info["width"],
            height=info["height"],
            image_format=info["image_format"],
            mime_type=info["mime_type"],
            size_bytes=info["size_bytes"],
            sha256=info["sha256"],
            perceptual_hash=info["perceptual_hash"],
            raw_bytes=raw_bytes,
            thumbnail_bytes=thumb_bytes,
            metadata={"color_mode": info["color_mode"]},
        )
    ]
