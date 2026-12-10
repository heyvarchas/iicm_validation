import gzip
import io
from pathlib import Path
import struct
import zipfile

from PIL import Image, ImageDraw
from pypdf import PdfReader, PdfWriter

from app.core.config import Settings
from app.core.storage import StorageManager
from app.processing.image_extraction import (
    ExtractionFileInput,
    ImageExtractionPipeline,
    hamming_distance,
)


def _patterned_image_bytes(
    *,
    fmt: str = "PNG",
    size: tuple[int, int] = (128, 96),
    seed_shift: int = 0,
) -> bytes:
    """Generate a visually structured raster image with non-trivial dHash gradients."""
    img = Image.new("RGB", size, (25, 35, 55))
    draw = ImageDraw.Draw(img)
    w, h = size
    # Draw distinct asymmetric shapes so different seeds produce distinct dHashes,
    # while scaled versions of the same seed produce near-identical dHashes!
    if seed_shift == 0:
        draw.rectangle([0, 0, w // 2, h], fill=(220, 90, 40))
        draw.ellipse([w // 3, h // 4, w - 10, h - 10], fill=(40, 190, 210))
        draw.line([(0, 0), (w, h)], fill=(250, 240, 60), width=max(2, w // 20))
    elif seed_shift == 1:
        draw.rectangle([0, h // 2, w, h], fill=(30, 180, 90))
        draw.polygon([(w // 2, 5), (w - 8, h - 8), (8, h - 8)], fill=(230, 200, 30))
    else:
        draw.rectangle([w // 2, 0, w, h], fill=(180, 40, 190))
        draw.rectangle([10, 10, w // 2 - 5, h // 2], fill=(245, 245, 245))
    buf = io.BytesIO()
    img.save(buf, format=fmt)
    return buf.getvalue()


def _make_pdf_with_embedded_images(images: list[bytes]) -> bytes:
    """Create a real multi-page PDF containing genuine embedded raster XObject images."""
    writer = PdfWriter()
    for img_bytes in images:
        pil_img = Image.open(io.BytesIO(img_bytes)).convert("RGB")
        single_pdf = io.BytesIO()
        pil_img.save(single_pdf, format="PDF")
        single_pdf.seek(0)
        page_reader = PdfReader(single_pdf)
        writer.add_page(page_reader.pages[0])
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def _make_docx_with_images(images: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("word/document.xml", "<w:document><w:body/></w:document>")
        for name, data in images.items():
            zf.writestr(f"word/media/{name}", data)
    return buf.getvalue()


def _make_pptx_with_images(slide_images: dict[int, tuple[str, bytes]]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("ppt/presentation.xml", "<p:presentation/>")
        for slide_num, (name, data) in slide_images.items():
            zf.writestr(f"ppt/media/{name}", data)
            rels_xml = (
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                f'<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" Target="../media/{name}"/>'
                "</Relationships>"
            )
            zf.writestr(f"ppt/slides/_rels/slide{slide_num}.xml.rels", rels_xml)
    return buf.getvalue()


def _make_blend_with_packed_image(img_bytes: bytes, *, compressed: bool = False) -> bytes:
    """Create a valid read-only Blender BHead binary containing a packed image DATA block."""
    # Header: BLENDER, '-' (8-byte ptr), 'v' (little-endian), '305' (version)
    header = b"BLENDER-v305"
    # BHead for 64-bit little endian: <4sIQII (code, size, old_ptr, sdna_idx, count)
    data_bhead = struct.pack("<4sIQII", b"DATA", len(img_bytes), 0x1000, 0, 1)
    end_bhead = struct.pack("<4sIQII", b"ENDB", 0, 0, 0, 0)
    raw = header + data_bhead + img_bytes + end_bhead
    return gzip.compress(raw) if compressed else raw


def test_image_extraction_standalone_documents_project_dedup_and_errors(tmp_path: Path) -> None:
    storage = StorageManager(tmp_path / "storage")
    storage.ensure_directories()
    work = tmp_path / "files"
    work.mkdir()

    img_a_128 = _patterned_image_bytes(fmt="PNG", size=(128, 96), seed_shift=0)
    img_a_256 = _patterned_image_bytes(fmt="JPEG", size=(256, 192), seed_shift=0)  # Near-duplicate!
    img_b_jpg = _patterned_image_bytes(fmt="JPEG", size=(120, 90), seed_shift=1)
    img_c_png = _patterned_image_bytes(fmt="PNG", size=(140, 100), seed_shift=2)
    tiny_icon = _patterned_image_bytes(fmt="PNG", size=(16, 16), seed_shift=0)

    # Write realistic test files
    p_png = work / "47_PSB_standalone.png"
    p_png.write_bytes(img_a_128)

    p_jpg_near = work / "47_PSB_standalone_highres.jpg"
    p_jpg_near.write_bytes(img_a_256)

    p_pdf = work / "47_PSB_writeup.pdf"
    # Embed exact duplicate of img_a_128 AND distinct img_b_jpg in PDF
    p_pdf.write_bytes(_make_pdf_with_embedded_images([img_a_128, img_b_jpg]))

    p_docx = work / "47_PSB_notes.docx"
    p_docx.write_bytes(
        _make_docx_with_images(
            {
                "image1.png": img_a_128,  # exact duplicate of standalone PNG
                "image2.png": img_c_png,
                "tiny_icon.png": tiny_icon,  # should be filtered out
                "vector.emf": b"EMF-BINARY",  # should be marked not_assessable
            }
        )
    )

    p_pptx = work / "47_PSB_slides.pptx"
    p_pptx.write_bytes(
        _make_pptx_with_images(
            {
                1: ("slide1_ref.jpg", img_b_jpg),
                3: ("slide3_art.png", img_c_png),
            }
        )
    )

    p_blend = work / "47_3DS_model.blend"
    p_blend.write_bytes(_make_blend_with_packed_image(img_c_png, compressed=True))

    p_corrupt = work / "47_PSB_corrupt.png"
    p_corrupt.write_bytes(b"\x89PNG\r\n\x1a\nBROKEN_DATA")

    p_ztl = work / "47_3DS_sculpt.ztl"
    p_ztl.write_bytes(b"ZBRUSH-PROPRIETARY-BINARY")

    p_psd_stub = work / "47_PSB_stub.psd"
    p_psd_stub.write_bytes(b"8BPS\x00\x01" + b"\x00" * 40)

    p_video = work / "47_O3DA_clip.mp4"
    p_video.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64)

    inputs = [
        ExtractionFileInput("f1", "standalone.png", p_png.name, p_png, "png", "image"),
        ExtractionFileInput("f2", "standalone_highres.jpg", p_jpg_near.name, p_jpg_near, "jpeg", "image"),
        ExtractionFileInput("f3", "writeup.pdf", p_pdf.name, p_pdf, "pdf", "document"),
        ExtractionFileInput("f4", "notes.docx", p_docx.name, p_docx, "docx", "document"),
        ExtractionFileInput("f5", "slides.pptx", p_pptx.name, p_pptx, "pptx", "document"),
        ExtractionFileInput("f6", "model.blend", p_blend.name, p_blend, "blend", "model_3d"),
        ExtractionFileInput(
            "f7", "corrupt.png", None, p_corrupt, "corrupted", "image", is_corrupted=True, corrupted_reason="Truncated PNG"
        ),
        ExtractionFileInput("f8", "sculpt.ztl", p_ztl.name, p_ztl, "ztl", "model_3d"),
        ExtractionFileInput("f9", "stub.psd", p_psd_stub.name, p_psd_stub, "psd", "source_design"),
        ExtractionFileInput("f10", "clip.mp4", p_video.name, p_video, "mp4", "video"),
    ]

    pipeline = ImageExtractionPipeline(storage=storage, settings=Settings())
    result = pipeline.extract_for_submission(submission_id="sub_img_ext_01", files=inputs)

    # Video skipped (not split into frames)
    assert "clip.mp4" in result.skipped_video_files

    # Verify standalone images
    standalone = [c for c in result.candidates if c.is_standalone and c.assessable]
    assert len(standalone) == 2
    assert standalone[0].parent_file_id == "f1"
    assert standalone[1].parent_file_id == "f2"
    # Verify near-duplicate detection between 128x96 PNG and 256x192 JPEG of same image!
    assert standalone[0].sha256 != standalone[1].sha256
    assert standalone[1].is_exact_duplicate is False
    assert standalone[1].near_duplicate_of_temp_key == standalone[0].temp_key
    assert standalone[1].near_duplicate_hamming_distance is not None
    assert (
        hamming_distance(standalone[0].perceptual_hash or "", standalone[1].perceptual_hash or "")
        <= 6
    )

    # Verify PDF embedded images (2 images extracted with page locations)
    pdf_imgs = [c for c in result.candidates if c.parent_file_id == "f3" and c.assessable]
    assert len(pdf_imgs) == 2
    assert any("page 1" in c.image_location for c in pdf_imgs)
    assert any("page 2" in c.image_location for c in pdf_imgs)

    # Verify DOCX embedded images: 2 raster extracted (1 exact dup), 1 tiny icon filtered, 1 EMF not assessable
    docx_items = [c for c in result.candidates if c.parent_file_id == "f4"]
    docx_assessable = [c for c in docx_items if c.assessable and not c.filtered_out]
    docx_filtered = [c for c in docx_items if c.filtered_out]
    docx_not_assessable = [c for c in docx_items if not c.assessable]
    assert len(docx_assessable) == 2
    assert len(docx_filtered) == 1
    assert "16x16" in (docx_filtered[0].filter_reason or "")
    assert len(docx_not_assessable) == 1
    assert "emf" in (docx_not_assessable[0].not_assessable_reason or "").lower()
    # Exact duplicate of standalone PNG detected while retaining parent traceability
    dup_docx = [c for c in docx_assessable if c.is_exact_duplicate]
    assert len(dup_docx) == 1
    assert dup_docx[0].duplicate_of_temp_key == standalone[0].temp_key

    # Verify PPTX slide-level traceability
    pptx_imgs = [c for c in result.candidates if c.parent_file_id == "f5" and c.assessable]
    assert len(pptx_imgs) == 2
    assert any("slide 1" in c.image_location for c in pptx_imgs)
    assert any("slide 3" in c.image_location for c in pptx_imgs)

    # Verify Blender packed texture extraction (gzip-compressed .blend!)
    blend_imgs = [c for c in result.candidates if c.parent_file_id == "f6" and c.assessable]
    assert len(blend_imgs) == 1
    assert blend_imgs[0].extraction_method == "blend_packed_extractor"
    assert blend_imgs[0].is_exact_duplicate is True  # matches img_c_png from DOCX

    # Verify corrupted image, unsupported .ztl, and stub .psd are explicitly marked not_assessable
    for fid in ("f7", "f8", "f9"):
        notices = [c for c in result.candidates if c.parent_file_id == fid]
        assert len(notices) == 1
        assert notices[0].assessable is False
        assert notices[0].not_assessable_reason

    # Thumbnails and extracted files were written to disk
    for c in result.candidates:
        if c.assessable and not c.filtered_out:
            assert c.extracted_storage_path is not None
            assert (storage.root / c.extracted_storage_path).is_file()
            assert c.thumbnail_storage_path is not None
            assert (storage.root / c.thumbnail_storage_path).is_file()
