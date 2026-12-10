from pathlib import Path
import shutil
from typing import Any

from PIL import Image, ImageColor, ImageOps

from app.core.config import Settings, get_settings
from app.processing.conversion.base import BaseConverter, ConversionRequest, ConversionResult
from app.processing.inspection.file_inspector import compute_sha256

SUPPORTED_IMAGE_SOURCES = ("jpeg", "png", "webp", "bmp", "tiff", "gif")
SUPPORTED_IMAGE_TARGETS = ("png", "jpeg", "webp", "bmp", "tiff")

PILLOW_FORMAT_MAP = {
    "jpeg": "JPEG",
    "png": "PNG",
    "webp": "WEBP",
    "bmp": "BMP",
    "tiff": "TIFF",
}


def _parse_background_rgb(hex_color: str) -> tuple[int, int, int]:
    try:
        rgb = ImageColor.getrgb(hex_color)
        return (rgb[0], rgb[1], rgb[2])
    except Exception:
        return (255, 255, 255)


class PillowImageConverter(BaseConverter):
    """
    Genuine raster image converter powered by Pillow.

    Preserves dimensions, EXIF orientation, color modes, and ICC profiles where feasible,
    and applies an explicit background-compositing policy whenever converting transparent
    images to non-alpha targets such as JPEG or BMP.
    """

    name = "pillow_image_converter"

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()

    def supported_pairs(self) -> set[tuple[str, str]]:
        pairs: set[tuple[str, str]] = set()
        for src in SUPPORTED_IMAGE_SOURCES:
            for dst in SUPPORTED_IMAGE_TARGETS:
                if src != dst:
                    pairs.add((src, dst))
        return pairs

    def convert(self, request: ConversionRequest) -> ConversionResult:
        src = request.source_path
        dst = request.target_path
        target_fmt = request.target_format.lower()
        pillow_fmt = PILLOW_FORMAT_MAP.get(target_fmt)

        if not pillow_fmt:
            return ConversionResult(
                success=False,
                converter_name=self.name,
                source_format=request.source_format,
                target_format=target_fmt,
                error_message=f"Unsupported Pillow target format '{target_fmt}'.",
            )

        if src.resolve() == dst.resolve():
            return ConversionResult(
                success=False,
                converter_name=self.name,
                source_format=request.source_format,
                target_format=target_fmt,
                error_message="Refusing to overwrite original source file in-place.",
            )

        dst.parent.mkdir(parents=True, exist_ok=True)
        details: dict[str, Any] = {}

        try:
            with Image.open(src) as img:
                img.load()
                icc_profile = img.info.get("icc_profile")
                original_mode = img.mode
                exif = img.getexif()
                exif_orientation = exif.get(274) if exif else None

                # Preserve visual orientation via EXIF transpose
                working = ImageOps.exif_transpose(img)
                exif_transposed = working is not img or (exif_orientation not in (None, 1))

                has_alpha = (
                    "A" in working.getbands()
                    or working.mode in ("RGBA", "LA", "PA")
                    or (working.mode == "P" and "transparency" in working.info)
                )

                transparency_composited = False
                composite_bg: str | None = None

                if target_fmt in ("jpeg", "bmp"):
                    if has_alpha:
                        rgba = working.convert("RGBA")
                        bg_rgb = _parse_background_rgb(self.settings.jpeg_composite_background)
                        background = Image.new("RGBA", rgba.size, (*bg_rgb, 255))
                        composited = Image.alpha_composite(background, rgba).convert("RGB")
                        working = composited
                        transparency_composited = True
                        composite_bg = self.settings.jpeg_composite_background
                    elif working.mode not in ("RGB", "L"):
                        working = working.convert("RGB")
                elif target_fmt == "png":
                    if working.mode == "CMYK":
                        working = working.convert("RGB")
                    elif working.mode == "P" and "transparency" in working.info:
                        working = working.convert("RGBA")
                elif target_fmt == "webp":
                    if working.mode not in ("RGB", "RGBA"):
                        working = working.convert("RGBA" if has_alpha else "RGB")

                save_kwargs: dict[str, Any] = {}
                if icc_profile and target_fmt in ("jpeg", "png", "webp", "tiff"):
                    save_kwargs["icc_profile"] = icc_profile
                if target_fmt == "jpeg":
                    save_kwargs["quality"] = self.settings.jpeg_quality
                    save_kwargs["subsampling"] = 0
                    save_kwargs["optimize"] = True
                elif target_fmt == "png":
                    save_kwargs["optimize"] = True
                elif target_fmt == "webp":
                    save_kwargs["quality"] = self.settings.jpeg_quality

                working.save(dst, format=pillow_fmt, **save_kwargs)

                details = {
                    "original_mode": original_mode,
                    "output_mode": working.mode,
                    "width": working.width,
                    "height": working.height,
                    "exif_orientation_original": exif_orientation,
                    "exif_transposed": exif_transposed,
                    "had_alpha": bool(has_alpha),
                    "transparency_composited": transparency_composited,
                    "composite_background": composite_bg,
                    "icc_profile_preserved": bool(icc_profile and "icc_profile" in save_kwargs),
                }

            output_size = dst.stat().st_size
            output_sha = compute_sha256(dst)
            return ConversionResult(
                success=True,
                converter_name=self.name,
                source_format=request.source_format,
                target_format=target_fmt,
                output_path=dst,
                output_size_bytes=output_size,
                output_sha256=output_sha,
                details=details,
            )
        except Exception as exc:
            failed_copy: Path | None = None
            if dst.exists():
                if request.failed_artifacts_dir:
                    request.failed_artifacts_dir.mkdir(parents=True, exist_ok=True)
                    failed_copy = request.failed_artifacts_dir / dst.name
                    shutil.move(str(dst), str(failed_copy))
                else:
                    dst.unlink(missing_ok=True)
            return ConversionResult(
                success=False,
                converter_name=self.name,
                source_format=request.source_format,
                target_format=target_fmt,
                error_message=f"Image conversion failed ({request.source_format} -> {target_fmt}): {exc}",
                details=details,
                failed_artifact_path=failed_copy,
            )
