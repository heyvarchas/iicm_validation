from dataclasses import dataclass
import re

from app.core.config import Settings, get_settings

_TINY_ICON_NAME_RE = re.compile(r"(favicon|bullet|spacer|icon[_-]?(?:16|24|32))", re.IGNORECASE)


@dataclass(frozen=True)
class ImageFilterConfig:
    """
    Configurable filtering criteria to exclude insignificant UI artifacts,
    tiny icons, tracking pixels, and extreme divider strips from reverse image search.
    """

    min_width: int = 32
    min_height: int = 32
    min_area: int = 1024
    max_aspect_ratio: float = 20.0
    max_images_per_file: int = 100
    extract_video_frames: bool = False

    @classmethod
    def from_settings(cls, settings: Settings | None = None) -> "ImageFilterConfig":
        cfg = settings or get_settings()
        return cls(
            min_width=cfg.image_extraction_min_width,
            min_height=cfg.image_extraction_min_height,
            min_area=cfg.image_extraction_min_area,
            max_aspect_ratio=cfg.image_extraction_max_aspect_ratio,
            max_images_per_file=cfg.image_extraction_max_per_file,
            extract_video_frames=cfg.image_extraction_extract_video_frames,
        )

    def evaluate(
        self,
        *,
        width: int | None,
        height: int | None,
        image_location: str = "",
        is_standalone: bool = False,
    ) -> tuple[bool, str | None]:
        """
        Return (should_filter_out, reason).
        Filtered images remain auditable in the extraction log without wasting
        reverse-image-search requests on insignificant icons/UI chrome.
        """
        if width is None or height is None or width <= 0 or height <= 0:
            return True, "Image has zero or invalid dimensions."

        area = width * height
        if width < self.min_width or height < self.min_height:
            return (
                True,
                f"Filtered out as tiny icon/UI element ({width}x{height}px < minimum "
                f"{self.min_width}x{self.min_height}px).",
            )
        if area < self.min_area:
            return (
                True,
                f"Filtered out due to small pixel area ({area}px^2 < minimum {self.min_area}px^2).",
            )

        ratio = max(width / height, height / width)
        if ratio > self.max_aspect_ratio:
            return (
                True,
                f"Filtered out as decorative divider/banner strip (aspect ratio {ratio:.1f}:1 "
                f"> limit {self.max_aspect_ratio:.1f}:1).",
            )

        # Embedded tiny icons named favicon/bullet/spacer up to 64x64
        if not is_standalone and max(width, height) <= 64 and _TINY_ICON_NAME_RE.search(image_location):
            return (
                True,
                f"Filtered out as embedded UI icon/chrome ('{image_location}', {width}x{height}px).",
            )

        return False, None
