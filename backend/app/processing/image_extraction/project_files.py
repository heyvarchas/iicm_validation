import gzip
import io
from pathlib import Path
import struct
import zipfile

from PIL import Image

from app.processing.image_extraction.documents import extract_pdf_images
from app.processing.image_extraction.hashing import (
    decode_and_fingerprint_image,
    render_thumbnail_jpeg,
)
from app.processing.image_extraction.models import ExtractedImageCandidate

# Maximum decompressed bytes read when safely inspecting a .blend file
MAX_BLEND_SCAN_BYTES = 100 * 1024 * 1024  # 100 MB

UNSUPPORTED_PROJECT_FORMATS = frozenset(
    {
        "eps",
        "xcf",
        "fig",
        "xd",
        "indd",
        "fbx",
        "obj",
        "stl",
        "zpr",
        "ztl",
        "c4d",
        "ma",
        "mb",
        "nom",
        "gltf",
        "doc",
        "rtf",
    }
)


def extract_psd_images(
    *,
    file_path: Path,
    parent_file_id: str,
    parent_original_path: str,
    parent_final_path: str | None,
    key_prefix: str,
    max_images: int = 50,
) -> list[ExtractedImageCandidate]:
    """
    Safely inspect a Photoshop PSD/PSB file in read-only mode via Pillow's PsdImagePlugin.
    Extracts the merged composite and decodable raster layers when available.
    Records an explicit non-assessable result for PSB or header-only/unsupported PSDs.
    """
    try:
        head = file_path.read_bytes()[:12]
    except OSError as exc:
        return [
            ExtractedImageCandidate(
                temp_key=f"{key_prefix}:read_err",
                parent_file_id=parent_file_id,
                parent_original_path=parent_original_path,
                parent_final_path=parent_final_path,
                image_location="psd",
                extraction_method="psd_pillow_adapter",
                is_standalone=False,
                assessable=False,
                not_assessable_reason=f"Unable to read PSD/PSB file: {exc}",
                image_format="psd",
            )
        ]

    if len(head) >= 6 and head[:4] == b"8BPS" and head[4:6] == b"\x00\x02":
        return [
            ExtractedImageCandidate(
                temp_key=f"{key_prefix}:psb_unsupported",
                parent_file_id=parent_file_id,
                parent_original_path=parent_original_path,
                parent_final_path=parent_final_path,
                image_location="psb (Large Document Format)",
                extraction_method="psd_pillow_adapter",
                is_standalone=False,
                assessable=False,
                not_assessable_reason=(
                    "Photoshop PSB (Large Document Format, version 2) is not supported for "
                    "non-destructive raster extraction by the installed read-only adapter."
                ),
                image_format="psb",
            )
        ]

    extracted: list[ExtractedImageCandidate] = []
    try:
        with Image.open(file_path) as psd_img:
            # 1. Extract merged composite preview
            psd_img.load()
            buf = io.BytesIO()
            comp = psd_img.convert("RGBA") if "A" in psd_img.getbands() else psd_img.convert("RGB")
            comp.save(buf, format="PNG")
            comp_bytes = buf.getvalue()
            decoded, info = decode_and_fingerprint_image(comp_bytes)
            try:
                thumb_bytes = render_thumbnail_jpeg(decoded)
            finally:
                decoded.close()

            extracted.append(
                ExtractedImageCandidate(
                    temp_key=f"{key_prefix}:composite",
                    parent_file_id=parent_file_id,
                    parent_original_path=parent_original_path,
                    parent_final_path=parent_final_path,
                    image_location="psd:composite",
                    extraction_method="psd_pillow_adapter",
                    is_standalone=False,
                    assessable=True,
                    width=info["width"],
                    height=info["height"],
                    image_format=info["image_format"],
                    mime_type=info["mime_type"],
                    size_bytes=info["size_bytes"],
                    sha256=info["sha256"],
                    perceptual_hash=info["perceptual_hash"],
                    raw_bytes=comp_bytes,
                    thumbnail_bytes=thumb_bytes,
                    metadata={"psd_source": "composite"},
                )
            )

            # 2. Extract individual raster layers exposed by Pillow (if any)
            layers = getattr(psd_img, "layers", None) or []
            for layer_idx, layer_tuple in enumerate(layers[: max(max_images - 1, 0)], start=1):
                try:
                    layer_name = str(layer_tuple[0]) if layer_tuple else f"layer_{layer_idx}"
                    psd_img.seek(layer_idx)
                    psd_img.load()
                    lbuf = io.BytesIO()
                    limg = (
                        psd_img.convert("RGBA")
                        if "A" in psd_img.getbands()
                        else psd_img.convert("RGB")
                    )
                    limg.save(lbuf, format="PNG")
                    lbytes = lbuf.getvalue()
                    ldec, linfo = decode_and_fingerprint_image(lbytes)
                    try:
                        lthumb = render_thumbnail_jpeg(ldec)
                    finally:
                        ldec.close()
                    extracted.append(
                        ExtractedImageCandidate(
                            temp_key=f"{key_prefix}:layer_{layer_idx}",
                            parent_file_id=parent_file_id,
                            parent_original_path=parent_original_path,
                            parent_final_path=parent_final_path,
                            image_location=f"psd:layer:{layer_idx}:{layer_name}",
                            extraction_method="psd_pillow_adapter",
                            is_standalone=False,
                            assessable=True,
                            width=linfo["width"],
                            height=linfo["height"],
                            image_format=linfo["image_format"],
                            mime_type=linfo["mime_type"],
                            size_bytes=linfo["size_bytes"],
                            sha256=linfo["sha256"],
                            perceptual_hash=linfo["perceptual_hash"],
                            raw_bytes=lbytes,
                            thumbnail_bytes=lthumb,
                            metadata={"psd_source": "layer", "layer_name": layer_name},
                        )
                    )
                except Exception:
                    continue
    except Exception as exc:
        return [
            ExtractedImageCandidate(
                temp_key=f"{key_prefix}:psd_unreadable",
                parent_file_id=parent_file_id,
                parent_original_path=parent_original_path,
                parent_final_path=parent_final_path,
                image_location="psd",
                extraction_method="psd_pillow_adapter",
                is_standalone=False,
                assessable=False,
                not_assessable_reason=(
                    "PSD file contains no safely decodable composite/raster image data "
                    f"(header-only, incompatible compression, or unsupported color depth): "
                    f"{exc.__class__.__name__}: {exc}"
                ),
                image_format="psd",
            )
        ]

    return extracted


def _read_blend_bytes(file_path: Path) -> bytes:
    """Safely read raw or gzip-compressed .blend bytes with a strict upper bound."""
    with file_path.open("rb") as fh:
        magic = fh.read(2)
    if magic == b"\x1f\x8b":
        with gzip.open(file_path, "rb") as gz:
            data = gz.read(MAX_BLEND_SCAN_BYTES + 1)
    else:
        with file_path.open("rb") as fh:
            data = fh.read(MAX_BLEND_SCAN_BYTES + 1)
    if len(data) > MAX_BLEND_SCAN_BYTES:
        raise ValueError(
            f"Blender file exceeds safe inspection limit of {MAX_BLEND_SCAN_BYTES // (1024 * 1024)} MB."
        )
    return data


def _extract_packed_images_from_blend_blocks(data: bytes, max_images: int) -> list[tuple[str, bytes]]:
    """
    Parse Blender BHead blocks read-only and extract packed image DATA blocks
    whose payloads start with recognized raster image signatures (PNG, JPEG, WEBP,
    BMP, TIFF, GIF).
    """
    if len(data) < 12 or not data.startswith(b"BLENDER"):
        raise ValueError("Missing BLENDER binary header.")

    ptr_char = chr(data[7])
    endian_char = chr(data[8])
    if ptr_char == "_":
        ptr_size = 4
    elif ptr_char == "-":
        ptr_size = 8
    else:
        raise ValueError(f"Unsupported Blender pointer size marker '{ptr_char}'.")

    endian = "<" if endian_char == "v" else ">" if endian_char == "V" else None
    if endian is None:
        raise ValueError(f"Unsupported Blender endianness marker '{endian_char}'.")

    header_fmt = f"{endian}4sI{'I' if ptr_size == 4 else 'Q'}II"
    header_size = struct.calcsize(header_fmt)

    found: list[tuple[str, bytes]] = []
    offset = 12
    data_len = len(data)
    block_idx = 0

    while offset + header_size <= data_len and len(found) < max_images:
        code_raw, block_size, _old_ptr, _sdna_idx, _count = struct.unpack_from(
            header_fmt, data, offset
        )
        code = code_raw.rstrip(b"\x00").decode("ascii", errors="ignore")
        payload_start = offset + header_size
        payload_end = payload_start + block_size
        if payload_end > data_len:
            break

        if code == "ENDB":
            break

        if code == "DATA" and block_size >= 16:
            payload = data[payload_start:payload_end]
            if (
                payload.startswith(b"\x89PNG\r\n\x1a\n")
                or payload.startswith(b"\xff\xd8\xff")
                or (payload.startswith(b"RIFF") and payload[8:12] == b"WEBP")
                or payload.startswith((b"II*\x00", b"MM\x00*", b"GIF87a", b"GIF89a"))
            ):
                block_idx += 1
                found.append((f"blend:packed_data_block_{block_idx}", payload))

        offset = payload_end

    return found


def extract_blend_images(
    *,
    file_path: Path,
    parent_file_id: str,
    parent_original_path: str,
    parent_final_path: str | None,
    key_prefix: str,
    max_images: int = 50,
) -> list[ExtractedImageCandidate]:
    """
    Safely inspect a Blender (.blend) project file in read-only mode to extract
    packed image textures without executing Blender scripts or modifying the file.
    """
    try:
        data = _read_blend_bytes(file_path)
        packed = _extract_packed_images_from_blend_blocks(data, max_images=max_images)
    except Exception as exc:
        return [
            ExtractedImageCandidate(
                temp_key=f"{key_prefix}:blend_err",
                parent_file_id=parent_file_id,
                parent_original_path=parent_original_path,
                parent_final_path=parent_final_path,
                image_location="blend",
                extraction_method="blend_packed_extractor",
                is_standalone=False,
                assessable=False,
                not_assessable_reason=(
                    f"Blender project could not be parsed for packed textures: "
                    f"{exc.__class__.__name__}: {exc}"
                ),
                image_format="blend",
            )
        ]

    if not packed:
        return [
            ExtractedImageCandidate(
                temp_key=f"{key_prefix}:no_packed",
                parent_file_id=parent_file_id,
                parent_original_path=parent_original_path,
                parent_final_path=parent_final_path,
                image_location="blend (no packed raster textures)",
                extraction_method="blend_packed_extractor",
                is_standalone=False,
                assessable=False,
                not_assessable_reason=(
                    "No packed raster image textures were found inside this .blend file "
                    "(textures may be procedural, externally linked, or omitted)."
                ),
                image_format="blend",
            )
        ]

    results: list[ExtractedImageCandidate] = []
    for idx, (loc, payload) in enumerate(packed, start=1):
        try:
            img, info = decode_and_fingerprint_image(payload)
            try:
                thumb = render_thumbnail_jpeg(img)
            finally:
                img.close()
            results.append(
                ExtractedImageCandidate(
                    temp_key=f"{key_prefix}:packed_{idx}",
                    parent_file_id=parent_file_id,
                    parent_original_path=parent_original_path,
                    parent_final_path=parent_final_path,
                    image_location=loc,
                    extraction_method="blend_packed_extractor",
                    is_standalone=False,
                    assessable=True,
                    width=info["width"],
                    height=info["height"],
                    image_format=info["image_format"],
                    mime_type=info["mime_type"],
                    size_bytes=info["size_bytes"],
                    sha256=info["sha256"],
                    perceptual_hash=info["perceptual_hash"],
                    raw_bytes=payload,
                    thumbnail_bytes=thumb,
                    metadata={"blend_packed_index": idx},
                )
            )
        except Exception as exc:
            results.append(
                ExtractedImageCandidate(
                    temp_key=f"{key_prefix}:packed_{idx}_err",
                    parent_file_id=parent_file_id,
                    parent_original_path=parent_original_path,
                    parent_final_path=parent_final_path,
                    image_location=loc,
                    extraction_method="blend_packed_extractor",
                    is_standalone=False,
                    assessable=False,
                    not_assessable_reason=(
                        f"Packed Blender texture at {loc} could not be decoded: "
                        f"{exc.__class__.__name__}: {exc}"
                    ),
                )
            )
    return results


def extract_kra_images(
    *,
    file_path: Path,
    parent_file_id: str,
    parent_original_path: str,
    parent_final_path: str | None,
    key_prefix: str,
) -> list[ExtractedImageCandidate]:
    """Safely extract merged preview image from Krita (.kra) ZIP project files."""
    try:
        with zipfile.ZipFile(file_path, "r") as zf:
            for member in ("mergedimage.png", "preview.png"):
                if member in zf.namelist():
                    raw = zf.read(member)
                    img, info = decode_and_fingerprint_image(raw)
                    try:
                        thumb = render_thumbnail_jpeg(img)
                    finally:
                        img.close()
                    return [
                        ExtractedImageCandidate(
                            temp_key=f"{key_prefix}:kra_{member}",
                            parent_file_id=parent_file_id,
                            parent_original_path=parent_original_path,
                            parent_final_path=parent_final_path,
                            image_location=f"kra:{member}",
                            extraction_method="kra_zip_preview",
                            is_standalone=False,
                            assessable=True,
                            width=info["width"],
                            height=info["height"],
                            image_format=info["image_format"],
                            mime_type=info["mime_type"],
                            size_bytes=info["size_bytes"],
                            sha256=info["sha256"],
                            perceptual_hash=info["perceptual_hash"],
                            raw_bytes=raw,
                            thumbnail_bytes=thumb,
                        )
                    ]
    except Exception as exc:
        return [
            ExtractedImageCandidate(
                temp_key=f"{key_prefix}:kra_err",
                parent_file_id=parent_file_id,
                parent_original_path=parent_original_path,
                parent_final_path=parent_final_path,
                image_location="kra",
                extraction_method="kra_zip_preview",
                is_standalone=False,
                assessable=False,
                not_assessable_reason=f"Krita project could not be extracted: {exc}",
            )
        ]

    return [
        ExtractedImageCandidate(
            temp_key=f"{key_prefix}:kra_empty",
            parent_file_id=parent_file_id,
            parent_original_path=parent_original_path,
            parent_final_path=parent_final_path,
            image_location="kra",
            extraction_method="kra_zip_preview",
            is_standalone=False,
            assessable=False,
            not_assessable_reason="Krita archive does not contain mergedimage.png or preview.png.",
        )
    ]


def extract_ai_images(
    *,
    file_path: Path,
    parent_file_id: str,
    parent_original_path: str,
    parent_final_path: str | None,
    key_prefix: str,
    max_images: int = 50,
) -> list[ExtractedImageCandidate]:
    """Attempt safe PDF-stream image extraction on modern PDF-compatible .ai files."""
    try:
        head = file_path.read_bytes()[:8]
    except OSError:
        head = b""
    if head.startswith(b"%PDF-"):
        pdf_imgs = extract_pdf_images(
            file_path=file_path,
            parent_file_id=parent_file_id,
            parent_original_path=parent_original_path,
            parent_final_path=parent_final_path,
            key_prefix=key_prefix,
            max_images=max_images,
        )
        if pdf_imgs:
            return pdf_imgs

    return [
        ExtractedImageCandidate(
            temp_key=f"{key_prefix}:ai_unsupported",
            parent_file_id=parent_file_id,
            parent_original_path=parent_original_path,
            parent_final_path=parent_final_path,
            image_location="ai (vector / proprietary)",
            extraction_method="unsupported_project_format",
            is_standalone=False,
            assessable=False,
            not_assessable_reason=(
                "Adobe Illustrator (.ai) file contains no safely extractable embedded raster "
                "images in a PDF-compatible stream."
            ),
            image_format="ai",
        )
    ]


def make_unsupported_project_notice(
    *,
    detected_format: str,
    parent_file_id: str,
    parent_original_path: str,
    parent_final_path: str | None,
    key_prefix: str,
) -> ExtractedImageCandidate:
    return ExtractedImageCandidate(
        temp_key=f"{key_prefix}:unsupported",
        parent_file_id=parent_file_id,
        parent_original_path=parent_original_path,
        parent_final_path=parent_final_path,
        image_location=f"{detected_format} project file",
        extraction_method="unsupported_project_format",
        is_standalone=False,
        assessable=False,
        not_assessable_reason=(
            f"Safe non-destructive embedded image extraction is not supported for "
            f"proprietary/3D project format '{detected_format.upper()}'."
        ),
        image_format=detected_format,
    )
