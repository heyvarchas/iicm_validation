import io
from pathlib import Path, PurePosixPath
import re
import xml.etree.ElementTree as ET
import zipfile

from PIL import Image
from pypdf import PdfReader

from app.processing.image_extraction.hashing import (
    decode_and_fingerprint_image,
    render_thumbnail_jpeg,
)
from app.processing.image_extraction.models import ExtractedImageCandidate

_NON_RASTER_MEDIA_EXTS = frozenset({".emf", ".wmf", ".svg", ".eps", ".wdp", ".xml"})
_SLIDE_RELS_RE = re.compile(r"^ppt/slides/_rels/slide(\d+)\.xml\.rels$")


def _normalize_image_bytes(img_obj: Image.Image | None, raw_data: bytes) -> tuple[bytes, Image.Image, dict]:
    """Decode raw bytes (or fall back to PIL Image object from pypdf) and compute fingerprint."""
    try:
        img, info = decode_and_fingerprint_image(raw_data)
        return raw_data, img, info
    except Exception:
        if img_obj is None:
            raise
        buf = io.BytesIO()
        converted = img_obj.convert("RGB") if img_obj.mode not in ("RGB", "RGBA", "L") else img_obj
        converted.save(buf, format="PNG")
        png_bytes = buf.getvalue()
        img, info = decode_and_fingerprint_image(png_bytes)
        return png_bytes, img, info


def extract_pdf_images(
    *,
    file_path: Path,
    parent_file_id: str,
    parent_original_path: str,
    parent_final_path: str | None,
    key_prefix: str,
    max_images: int = 100,
) -> list[ExtractedImageCandidate]:
    """Safely extract embedded raster images from PDF pages via pypdf."""
    results: list[ExtractedImageCandidate] = []
    try:
        reader = PdfReader(str(file_path))
        if reader.is_encrypted:
            return [
                ExtractedImageCandidate(
                    temp_key=f"{key_prefix}:encrypted",
                    parent_file_id=parent_file_id,
                    parent_original_path=parent_original_path,
                    parent_final_path=parent_final_path,
                    image_location="pdf (encrypted)",
                    extraction_method="pypdf_embedded",
                    is_standalone=False,
                    assessable=False,
                    not_assessable_reason="PDF is password-protected/encrypted; embedded images cannot be extracted.",
                )
            ]

        count = 0
        for page_idx, page in enumerate(reader.pages, start=1):
            try:
                page_images = list(page.images)
            except Exception as exc:
                results.append(
                    ExtractedImageCandidate(
                        temp_key=f"{key_prefix}:p{page_idx}_err",
                        parent_file_id=parent_file_id,
                        parent_original_path=parent_original_path,
                        parent_final_path=parent_final_path,
                        image_location=f"page {page_idx}",
                        extraction_method="pypdf_embedded",
                        is_standalone=False,
                        assessable=False,
                        not_assessable_reason=(
                            f"Failed to enumerate embedded images on PDF page {page_idx}: "
                            f"{exc.__class__.__name__}: {exc}"
                        ),
                    )
                )
                continue

            for img_idx, image_file in enumerate(page_images, start=1):
                if count >= max_images:
                    break
                count += 1
                img_name = getattr(image_file, "name", f"img_{img_idx}")
                location = f"page {page_idx}, image {img_idx} ({img_name})"
                try:
                    raw_data = bytes(getattr(image_file, "data", b"") or b"")
                    pil_obj = getattr(image_file, "image", None)
                    canonical_bytes, img, info = _normalize_image_bytes(pil_obj, raw_data)
                    try:
                        thumb_bytes = render_thumbnail_jpeg(img)
                    finally:
                        img.close()
                    results.append(
                        ExtractedImageCandidate(
                            temp_key=f"{key_prefix}:p{page_idx}_i{img_idx}",
                            parent_file_id=parent_file_id,
                            parent_original_path=parent_original_path,
                            parent_final_path=parent_final_path,
                            image_location=location,
                            extraction_method="pypdf_embedded",
                            is_standalone=False,
                            assessable=True,
                            width=info["width"],
                            height=info["height"],
                            image_format=info["image_format"],
                            mime_type=info["mime_type"],
                            size_bytes=info["size_bytes"],
                            sha256=info["sha256"],
                            perceptual_hash=info["perceptual_hash"],
                            raw_bytes=canonical_bytes,
                            thumbnail_bytes=thumb_bytes,
                            metadata={
                                "page_number": page_idx,
                                "image_index_on_page": img_idx,
                                "embedded_name": img_name,
                            },
                        )
                    )
                except Exception as exc:
                    results.append(
                        ExtractedImageCandidate(
                            temp_key=f"{key_prefix}:p{page_idx}_i{img_idx}_err",
                            parent_file_id=parent_file_id,
                            parent_original_path=parent_original_path,
                            parent_final_path=parent_final_path,
                            image_location=location,
                            extraction_method="pypdf_embedded",
                            is_standalone=False,
                            assessable=False,
                            not_assessable_reason=(
                                f"Embedded PDF image at {location} could not be decoded: "
                                f"{exc.__class__.__name__}: {exc}"
                            ),
                        )
                    )
            if count >= max_images:
                break
    except Exception as exc:
        return [
            ExtractedImageCandidate(
                temp_key=f"{key_prefix}:pdf_err",
                parent_file_id=parent_file_id,
                parent_original_path=parent_original_path,
                parent_final_path=parent_final_path,
                image_location="pdf",
                extraction_method="pypdf_embedded",
                is_standalone=False,
                assessable=False,
                not_assessable_reason=(
                    f"PDF could not be read for image extraction: {exc.__class__.__name__}: {exc}"
                ),
            )
        ]

    return results


def _map_pptx_media_to_slides(zf: zipfile.ZipFile) -> dict[str, list[int]]:
    """Parse ppt/slides/_rels/slide*.xml.rels to associate media paths with slide numbers."""
    media_slides: dict[str, list[int]] = {}
    for member in zf.namelist():
        match = _SLIDE_RELS_RE.match(member)
        if not match:
            continue
        slide_num = int(match.group(1))
        try:
            root = ET.fromstring(zf.read(member))
            for rel in root:
                target = rel.attrib.get("Target", "")
                if "media/" in target:
                    normalized = target.replace("\\", "/")
                    if normalized.startswith("../"):
                        normalized = "ppt/" + normalized[3:]
                    elif not normalized.startswith("ppt/"):
                        normalized = f"ppt/media/{PurePosixPath(normalized).name}"
                    media_slides.setdefault(normalized, [])
                    if slide_num not in media_slides[normalized]:
                        media_slides[normalized].append(slide_num)
        except Exception:
            continue
    for slides in media_slides.values():
        slides.sort()
    return media_slides


def _extract_zip_media_images(
    *,
    file_path: Path,
    media_prefixes: tuple[str, ...],
    extraction_method: str,
    doc_label: str,
    parent_file_id: str,
    parent_original_path: str,
    parent_final_path: str | None,
    key_prefix: str,
    max_images: int = 100,
    is_pptx: bool = False,
) -> list[ExtractedImageCandidate]:
    """Safely extract embedded raster media from ZIP-based documents (DOCX, PPTX, ODT)."""
    results: list[ExtractedImageCandidate] = []
    try:
        with zipfile.ZipFile(file_path, "r") as zf:
            slide_map = _map_pptx_media_to_slides(zf) if is_pptx else {}
            members = sorted(
                name
                for name in zf.namelist()
                if any(name.startswith(prefix) for prefix in media_prefixes)
                and not name.endswith("/")
            )

            for idx, member in enumerate(members[:max_images], start=1):
                ext = PurePosixPath(member).suffix.lower()
                if is_pptx and member in slide_map:
                    slides_str = ", ".join(str(s) for s in slide_map[member])
                    location = f"slide {slides_str} ({member})"
                else:
                    location = f"{doc_label}:{member}"

                if ext in _NON_RASTER_MEDIA_EXTS:
                    results.append(
                        ExtractedImageCandidate(
                            temp_key=f"{key_prefix}:m{idx}",
                            parent_file_id=parent_file_id,
                            parent_original_path=parent_original_path,
                            parent_final_path=parent_final_path,
                            image_location=location,
                            extraction_method=extraction_method,
                            is_standalone=False,
                            assessable=False,
                            not_assessable_reason=(
                                f"Embedded media '{member}' uses vector/metafile format '{ext}' "
                                "which is not directly assessable by raster reverse-image search."
                            ),
                            image_format=ext.lstrip(".") or None,
                        )
                    )
                    continue

                try:
                    raw_data = zf.read(member)
                    img, info = decode_and_fingerprint_image(raw_data)
                    try:
                        thumb_bytes = render_thumbnail_jpeg(img)
                    finally:
                        img.close()
                    results.append(
                        ExtractedImageCandidate(
                            temp_key=f"{key_prefix}:m{idx}",
                            parent_file_id=parent_file_id,
                            parent_original_path=parent_original_path,
                            parent_final_path=parent_final_path,
                            image_location=location,
                            extraction_method=extraction_method,
                            is_standalone=False,
                            assessable=True,
                            width=info["width"],
                            height=info["height"],
                            image_format=info["image_format"],
                            mime_type=info["mime_type"],
                            size_bytes=info["size_bytes"],
                            sha256=info["sha256"],
                            perceptual_hash=info["perceptual_hash"],
                            raw_bytes=raw_data,
                            thumbnail_bytes=thumb_bytes,
                            metadata={
                                "archive_member": member,
                                "slides": slide_map.get(member) if is_pptx else None,
                            },
                        )
                    )
                except Exception as exc:
                    results.append(
                        ExtractedImageCandidate(
                            temp_key=f"{key_prefix}:m{idx}_err",
                            parent_file_id=parent_file_id,
                            parent_original_path=parent_original_path,
                            parent_final_path=parent_final_path,
                            image_location=location,
                            extraction_method=extraction_method,
                            is_standalone=False,
                            assessable=False,
                            not_assessable_reason=(
                                f"Embedded image '{member}' in {doc_label.upper()} could not be decoded: "
                                f"{exc.__class__.__name__}: {exc}"
                            ),
                        )
                    )
    except Exception as exc:
        return [
            ExtractedImageCandidate(
                temp_key=f"{key_prefix}:zip_err",
                parent_file_id=parent_file_id,
                parent_original_path=parent_original_path,
                parent_final_path=parent_final_path,
                image_location=doc_label,
                extraction_method=extraction_method,
                is_standalone=False,
                assessable=False,
                not_assessable_reason=(
                    f"{doc_label.upper()} archive could not be read for image extraction: "
                    f"{exc.__class__.__name__}: {exc}"
                ),
            )
        ]

    return results


def extract_docx_images(
    *,
    file_path: Path,
    parent_file_id: str,
    parent_original_path: str,
    parent_final_path: str | None,
    key_prefix: str,
    max_images: int = 100,
) -> list[ExtractedImageCandidate]:
    return _extract_zip_media_images(
        file_path=file_path,
        media_prefixes=("word/media/",),
        extraction_method="ooxml_docx_media",
        doc_label="docx",
        parent_file_id=parent_file_id,
        parent_original_path=parent_original_path,
        parent_final_path=parent_final_path,
        key_prefix=key_prefix,
        max_images=max_images,
        is_pptx=False,
    )


def extract_pptx_images(
    *,
    file_path: Path,
    parent_file_id: str,
    parent_original_path: str,
    parent_final_path: str | None,
    key_prefix: str,
    max_images: int = 100,
) -> list[ExtractedImageCandidate]:
    return _extract_zip_media_images(
        file_path=file_path,
        media_prefixes=("ppt/media/",),
        extraction_method="ooxml_pptx_media",
        doc_label="pptx",
        parent_file_id=parent_file_id,
        parent_original_path=parent_original_path,
        parent_final_path=parent_final_path,
        key_prefix=key_prefix,
        max_images=max_images,
        is_pptx=True,
    )


def extract_odt_images(
    *,
    file_path: Path,
    parent_file_id: str,
    parent_original_path: str,
    parent_final_path: str | None,
    key_prefix: str,
    max_images: int = 100,
) -> list[ExtractedImageCandidate]:
    return _extract_zip_media_images(
        file_path=file_path,
        media_prefixes=("Pictures/",),
        extraction_method="odf_odt_pictures",
        doc_label="odt",
        parent_file_id=parent_file_id,
        parent_original_path=parent_original_path,
        parent_final_path=parent_final_path,
        key_prefix=key_prefix,
        max_images=max_images,
        is_pptx=False,
    )
