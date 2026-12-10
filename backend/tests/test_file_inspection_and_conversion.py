from pathlib import Path
import shutil
import subprocess

from PIL import Image
from pypdf import PdfWriter
import pytest

from app.core.config import Settings
from app.models.submission import DetectionStatus
from app.processing.conversion.base import ConversionRequest
from app.processing.conversion.registry import ConverterRegistry
from app.processing.inspection.file_inspector import FileInspector, compute_sha256


def _create_image(path: Path, fmt: str, mode: str = "RGB", size=(64, 48), color=(30, 120, 210)) -> Path:
    img = Image.new(mode, size, color)
    img.save(path, format=fmt)
    return path


def _create_pdf(path: Path) -> Path:
    writer = PdfWriter()
    writer.add_blank_page(width=300, height=300)
    with path.open("wb") as fh:
        writer.write(fh)
    return path


def test_file_inspector_detects_correct_mismatch_unknown_and_corrupted(tmp_path: Path) -> None:
    inspector = FileInspector()

    # 1. Correct extension
    valid_png = _create_image(tmp_path / "valid.png", "PNG")
    res_valid = inspector.inspect_file(valid_png, tmp_path)
    assert res_valid.detected_format == "png"
    assert res_valid.mime_type == "image/png"
    assert res_valid.detection_status == DetectionStatus.EXTENSION_MATCHES
    assert res_valid.technical_metadata["width"] == 64
    assert res_valid.technical_metadata["height"] == 48

    # 2. Incorrect extension: JPEG bytes disguised as .png
    disguised = tmp_path / "fake.png"
    Image.new("RGB", (40, 30), (200, 50, 50)).save(disguised, format="JPEG")
    res_mismatch = inspector.inspect_file(disguised, tmp_path)
    assert res_mismatch.original_extension == ".png"
    assert res_mismatch.detected_format == "jpeg"
    assert res_mismatch.mime_type == "image/jpeg"
    assert res_mismatch.detection_status == DetectionStatus.EXTENSION_MISMATCH

    # 3. Unknown binary format
    unknown = tmp_path / "mystery.xyz"
    unknown.write_bytes(b"\x00\x01\x02\x03\xfe\xed\xfa\xce" + bytes(range(128, 255)))
    res_unknown = inspector.inspect_file(unknown, tmp_path)
    assert res_unknown.detected_format == "unknown"
    assert res_unknown.detection_status == DetectionStatus.UNKNOWN_FORMAT

    # 4. Corrupted PNG (header starts like PNG then truncated garbage)
    corrupt_png = tmp_path / "broken.png"
    corrupt_png.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00\x01\x02corrupted")
    res_corrupt = inspector.inspect_file(corrupt_png, tmp_path)
    assert res_corrupt.detected_format == "corrupted"
    assert res_corrupt.detection_status == DetectionStatus.CORRUPTED
    assert res_corrupt.corrupted_reason is not None

    # 5. Valid PSD magic header
    psd_file = tmp_path / "source.psd"
    psd_file.write_bytes(b"8BPS\x00\x01" + b"\x00" * 32)
    res_psd = inspector.inspect_file(psd_file, tmp_path)
    assert res_psd.detected_format == "psd"
    assert res_psd.detection_status == DetectionStatus.EXTENSION_MATCHES

    # 6. Valid PDF
    pdf_file = _create_pdf(tmp_path / "writeup.pdf")
    res_pdf = inspector.inspect_file(pdf_file, tmp_path)
    assert res_pdf.detected_format == "pdf"
    assert res_pdf.detection_status == DetectionStatus.EXTENSION_MATCHES
    assert res_pdf.technical_metadata["page_count"] == 1


def test_image_conversions_preserve_originals_and_composite_transparency(tmp_path: Path) -> None:
    settings = Settings(jpeg_composite_background="#FFFFFF", jpeg_quality=95)
    registry = ConverterRegistry(settings)
    inspector = FileInspector()

    # JPG -> PNG
    src_jpg = _create_image(tmp_path / "orig.jpg", "JPEG", size=(80, 60))
    orig_jpg_sha = compute_sha256(src_jpg)
    out_png = tmp_path / "out" / "orig.png"
    r1 = registry.convert(
        ConversionRequest(
            source_path=src_jpg,
            target_path=out_png,
            source_format="jpeg",
            target_format="png",
        )
    )
    assert r1.success is True
    assert compute_sha256(src_jpg) == orig_jpg_sha  # original untouched
    insp1 = inspector.inspect_file(out_png, tmp_path / "out")
    assert insp1.detected_format == "png"
    assert insp1.technical_metadata["width"] == 80
    assert insp1.technical_metadata["height"] == 60

    # Transparent RGBA PNG -> JPEG (documented white background compositing)
    rgba_png = tmp_path / "transparent.png"
    rgba_img = Image.new("RGBA", (50, 50), (0, 0, 0, 0))  # fully transparent
    rgba_img.save(rgba_png, format="PNG")
    out_jpeg = tmp_path / "out" / "transparent.jpeg"
    r2 = registry.convert(
        ConversionRequest(
            source_path=rgba_png,
            target_path=out_jpeg,
            source_format="png",
            target_format="jpeg",
        )
    )
    assert r2.success is True
    assert r2.details["transparency_composited"] is True
    assert r2.details["composite_background"] == "#FFFFFF"
    insp2 = inspector.inspect_file(out_jpeg, tmp_path / "out")
    assert insp2.detected_format == "jpeg"
    # Verify composited pixel is white (#FFFFFF)
    with Image.open(out_jpeg) as check_img:
        r, g, b = check_img.getpixel((25, 25))
        assert (r, g, b) == (255, 255, 255)

    # WebP -> PNG
    src_webp = _create_image(tmp_path / "banner.webp", "WEBP", size=(64, 32))
    out_webp_png = tmp_path / "out" / "banner.png"
    r3 = registry.convert(
        ConversionRequest(
            source_path=src_webp,
            target_path=out_webp_png,
            source_format="webp",
            target_format="png",
        )
    )
    assert r3.success is True
    assert inspector.inspect_file(out_webp_png, tmp_path / "out").detected_format == "png"

    # Conversion failure on corrupted file
    bad_src = tmp_path / "bad.png"
    bad_src.write_bytes(b"\x89PNG\r\n\x1a\nBROKEN")
    r_fail = registry.convert(
        ConversionRequest(
            source_path=bad_src,
            target_path=tmp_path / "out" / "bad.jpeg",
            source_format="png",
            target_format="jpeg",
            failed_artifacts_dir=tmp_path / "failed",
        )
    )
    assert r_fail.success is False
    assert r_fail.error_message is not None


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")
def test_video_conversion_avi_to_mp4_real_ffmpeg(tmp_path: Path) -> None:
    registry = ConverterRegistry()
    inspector = FileInspector()

    # Synthesize a real 1-second AVI video clip using ffmpeg
    src_avi = tmp_path / "anim.avi"
    proc = subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc=duration=1:size=160x120:rate=24",
            "-c:v",
            "mpeg4",
            str(src_avi),
        ],
        capture_output=True,
        check=False,
    )
    assert proc.returncode == 0
    assert src_avi.exists()

    out_mp4 = tmp_path / "out" / "anim.mp4"
    res = registry.convert(
        ConversionRequest(
            source_path=src_avi,
            target_path=out_mp4,
            source_format="avi",
            target_format="mp4",
        )
    )
    assert res.success is True, res.error_message
    insp = inspector.inspect_file(out_mp4, tmp_path / "out")
    assert insp.detected_format == "mp4"
    assert insp.detection_status == DetectionStatus.EXTENSION_MATCHES
    assert insp.technical_metadata["width"] == 160
    assert insp.technical_metadata["height"] == 120


@pytest.mark.skipif(
    shutil.which("soffice") is None and shutil.which("libreoffice") is None,
    reason="LibreOffice headless not installed",
)
def test_document_conversion_rtf_to_pdf_real_libreoffice(tmp_path: Path) -> None:
    registry = ConverterRegistry()
    inspector = FileInspector()

    src_rtf = tmp_path / "writeup.rtf"
    src_rtf.write_text(
        r"{\rtf1\ansi Inter IIT Cultural Meet 9.0 Photoshop Battle Concept Writeup.}",
        encoding="utf-8",
    )
    out_pdf = tmp_path / "out" / "writeup.pdf"
    res = registry.convert(
        ConversionRequest(
            source_path=src_rtf,
            target_path=out_pdf,
            source_format="rtf",
            target_format="pdf",
        )
    )
    assert res.success is True, res.error_message
    insp = inspector.inspect_file(out_pdf, tmp_path / "out")
    assert insp.detected_format == "pdf"
    assert insp.detection_status == DetectionStatus.EXTENSION_MATCHES
    assert insp.technical_metadata["page_count"] >= 1
