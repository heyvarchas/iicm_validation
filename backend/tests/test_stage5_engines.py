import io
import json
from pathlib import Path
import struct
import subprocess
import zipfile

import numpy as np
from PIL import Image, PngImagePlugin
from pypdf import PdfReader, PdfWriter
import pytest

from app.core.config import Settings
from app.models.stage5 import AssessmentStatus, ScoreClassification
from app.processing.ai_assessment.code.engine import CodeAssessmentEngine
from app.processing.ai_assessment.design.engine import DesignProjectAssessmentEngine
from app.processing.ai_assessment.documents.engine import DocumentAssessmentEngine
from app.processing.ai_assessment.image.detectors import ImageAIDetector, ImageDetectorOutcome
from app.processing.ai_assessment.image.engine import ImageAssessmentEngine
from app.processing.ai_assessment.models import (
    AssessmentContext,
    DetectorInfo,
    NOT_ASSESSABLE_MESSAGE,
    RED_FLAG_WARNING,
)
from app.processing.ai_assessment.three_d.engine import ThreeDAssessmentEngine
from app.processing.ai_assessment.video.engine import VideoAssessmentEngine


def _make_textured_image(size=(256, 256), seed: int = 42) -> Image.Image:
    """Create a realistic textured RGB image with smooth gradients + natural-like noise."""
    rng = np.random.default_rng(seed)
    h, w = size[1], size[0]
    y = np.linspace(0, 1, h)[:, None]
    x = np.linspace(0, 1, w)[None, :]
    base_r = 110 + 70 * np.sin(3 * x) + 40 * np.cos(2 * y)
    base_g = 100 + 60 * np.cos(2 * x + y)
    base_b = 120 + 50 * np.sin(4 * y) + 15 * np.cos(2 * x)
    noise = rng.normal(0, 14, size=(h, w, 3))
    arr = np.stack([base_r, base_g, base_b], axis=-1) + noise
    arr = np.clip(arr, 0, 255).astype(np.uint8)
    return Image.fromarray(arr, mode="RGB")


def _make_ctx(
    tmp_path: Path,
    file_path: Path,
    *,
    detected_format: str,
    file_category: str = "image",
    is_corrupted: bool = False,
) -> AssessmentContext:
    return AssessmentContext(
        submission_id="sub_unit_test",
        file_id="fil_unit_001",
        file_path=file_path,
        filename=file_path.name,
        relative_path=file_path.name,
        detected_format=detected_format,
        file_category=file_category,
        original_extension=file_path.suffix.lower(),
        size_bytes=file_path.stat().st_size if file_path.is_file() else 0,
        temp_dir=tmp_path / "temp",
        is_corrupted=is_corrupted,
    )


class _StubImageDetector(ImageAIDetector):
    detector_name = "stub_ml_detector"
    model_version = "2.1.0"
    architecture = "Test Stub Classifier"
    intended_use = "Unit testing detector integration"
    deployment_mode = "local_ml"
    is_calibrated_probability = False
    known_limitations = ["Synthetic unit-test detector stub."]

    def __init__(self, score: float) -> None:
        self._score = score

    def is_configured(self) -> tuple[bool, str]:
        return True, "Stub ML detector configured."

    def predict(self, image_path: Path) -> ImageDetectorOutcome:
        info = self.descriptor()
        info.raw_output = {"score": self._score}
        info.interpretation = f"Stub detector returned {self._score:.1f}%."
        return ImageDetectorOutcome(
            detector_info=info,
            success=True,
            score_0_100=self._score,
            raw_payload={"score": self._score},
        )


def _build_synthetic_psd(
    *,
    layered: bool = True,
    psb: bool = False,
    width: int = 128,
    height: int = 128,
    include_xmp_ai: bool = False,
) -> bytes:
    """Build a valid minimal PSD/PSB binary file with Pillow-decodable raw RGB composite."""
    version = 2 if psb else 1
    header = b"8BPS" + struct.pack(">HHIHIIHH", version, 0, 0, 3, height, width, 8, 3)
    if psb:
        return header + b"\x00" * 32

    color_mode = struct.pack(">I", 0)

    # Image Resources (optional XMP)
    if include_xmp_ai:
        xmp_payload = (
            b'<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF><rdf:Description '
            b'xmp:CreatorTool="Adobe Firefly" iptc:DigitalSourceType="trainedAlgorithmicMedia"/>'
            b"</rdf:RDF></x:xmpmeta>"
        )
        res_block = b"8BIM" + struct.pack(">H", 1060) + b"\x00\x00" + struct.pack(">I", len(xmp_payload)) + xmp_payload
        if len(xmp_payload) % 2 == 1:
            res_block += b"\x00"
        image_resources = struct.pack(">I", len(res_block)) + res_block
    else:
        image_resources = struct.pack(">I", 0)

    # Layer and Mask Info
    if layered:
        # Build 2 valid layer records (1 raster + 1 adjustment) with spec-accurate channel data
        layer_chan_bytes = 2 + width * height  # compression=0 (2 bytes) + raw 8-bit plane

        def _layer_rec(name: str, extra_key: bytes | None = None, has_mask: bool = False) -> bytes:
            chan_info = b"".join(struct.pack(">hI", cid, layer_chan_bytes) for cid in (0, 1, 2))
            mask_data = struct.pack(">I", 20) + (b"\x00" * 20) if has_mask else struct.pack(">I", 0)
            blend_ranges = struct.pack(">I", 0)
            nb = name.encode("latin-1")
            pascal = bytes([len(nb)]) + nb
            while len(pascal) % 4 != 0:
                pascal += b"\x00"
            add_info = b""
            if extra_key:
                add_info = b"8BIM" + extra_key + struct.pack(">I", 4) + b"\x00\x00\x00\x00"
            extra = mask_data + blend_ranges + pascal + add_info
            return (
                struct.pack(">iiiiH", 0, 0, height, width, 3)
                + chan_info
                + b"8BIMnorm"
                + bytes([255, 0, 0, 0])
                + struct.pack(">I", len(extra))
                + extra
            )

        l1 = _layer_rec("Background", has_mask=True)
        l2 = _layer_rec("Curves Adjust", extra_key=b"curv")
        layer_img = np.asarray(_make_textured_image((width, height), seed=19), dtype=np.uint8)
        one_layer_pixels = b"".join(
            struct.pack(">H", 0) + layer_img[:, :, c].tobytes() for c in range(3)
        )
        chan_pixels = one_layer_pixels * 2
        layer_info_body = struct.pack(">h", 2) + l1 + l2 + chan_pixels
        if len(layer_info_body) % 2 == 1:
            layer_info_body += b"\x00"
        lmi_body = struct.pack(">I", len(layer_info_body)) + layer_info_body + struct.pack(">I", 0)
        lmi = struct.pack(">I", len(lmi_body)) + lmi_body
    else:
        lmi = struct.pack(">I", 0)

    # Image Data (uncompressed planar RGB composite so Pillow opens it cleanly!)
    img = _make_textured_image((width, height), seed=7)
    arr = np.asarray(img, dtype=np.uint8)
    planar = arr[:, :, 0].tobytes() + arr[:, :, 1].tobytes() + arr[:, :, 2].tobytes()
    image_data = struct.pack(">H", 0) + planar

    return header + color_mode + image_resources + lmi + image_data


def _build_synthetic_blend(
    *,
    include_packed_png: bytes | None = None,
    include_external_tex: bool = False,
    include_script: bool = False,
    ai_object_name: str | None = None,
) -> bytes:
    """Build a valid read-only Blender 3.5 binary file with SDNA, OB, ME, MA, IM, TX, and DATA blocks."""
    header = b"BLENDER-v305"
    blocks = bytearray()

    def _bhead(code: bytes, payload: bytes, *, old_ptr: int = 0x1000, sdna_idx: int = 0, count: int = 1) -> bytes:
        return struct.pack("<4sIQII", code, len(payload), old_ptr, sdna_idx, count) + payload

    # Minimal valid SDNA with structs: 0=Mesh (totvert, totedge, totpoly), 1=SubsurfModifierData, 2=NodesModifierData
    def _pad4(b: bytes) -> bytes:
        rem = len(b) % 4
        return b if rem == 0 else b + b"\x00" * (4 - rem)

    names = [b"totvert", b"totedge", b"totpoly", b"levels"]
    types = [b"int", b"Mesh", b"SubsurfModifierData", b"NodesModifierData"]
    tlens = [4, 12, 4, 4]
    sdna = bytearray(b"SDNA")
    sdna += b"NAME" + struct.pack("<I", len(names)) + _pad4(b"\x00".join(names) + b"\x00")
    sdna += b"TYPE" + struct.pack("<I", len(types)) + _pad4(b"\x00".join(types) + b"\x00")
    sdna += b"TLEN" + _pad4(struct.pack(f"<{len(tlens)}H", *tlens))
    sdna += b"STRC" + struct.pack("<I", 3)
    # struct 0: Mesh (type_idx=1, 3 int fields)
    sdna += struct.pack("<HH", 1, 3) + struct.pack("<HH", 0, 0) + struct.pack("<HH", 0, 1) + struct.pack("<HH", 0, 2)
    # struct 1: SubsurfModifierData (type_idx=2, 1 int field)
    sdna += struct.pack("<HH", 2, 1) + struct.pack("<HH", 0, 3)
    # struct 2: NodesModifierData (type_idx=3, 1 int field)
    sdna += struct.pack("<HH", 3, 1) + struct.pack("<HH", 0, 3)

    # Scene, Objects, Meshes, Modifiers, Material, Image, Script
    blocks += _bhead(b"SC\x00\x00", b"\x00" * 16 + b"SCScene\x00" + b"\x00" * 40)
    obj1_name = (ai_object_name or "HeroSculpt").encode("ascii")
    blocks += _bhead(b"OB\x00\x00", b"\x00" * 16 + b"OB" + obj1_name + b"\x00" + b"\x00" * 32)
    blocks += _bhead(b"OB\x00\x00", b"\x00" * 16 + b"OBCamera\x00" + b"\x00" * 32)
    # Mesh with totvert=1200, totedge=2400, totpoly=1200
    mesh_payload = struct.pack("<iii", 1200, 2400, 1200) + b"\x00" * 4 + b"MEHeroMesh\x00" + b"\x00" * 20
    blocks += _bhead(b"ME\x00\x00", mesh_payload, sdna_idx=0)
    # Modifiers
    blocks += _bhead(b"DATA", struct.pack("<i", 2), sdna_idx=1)
    blocks += _bhead(b"DATA", struct.pack("<i", 1), sdna_idx=2)
    # Material
    blocks += _bhead(b"MA\x00\x00", b"\x00" * 16 + b"MAClayShader\x00" + b"\x00" * 20)
    if include_external_tex:
        blocks += _bhead(
            b"IM\x00\x00",
            b"\x00" * 16 + b"IMAlbedo\x00" + b"//textures/clay_albedo.png\x00" + b"\x00" * 16,
        )
    if include_script:
        # Malicious-looking script text that MUST NEVER be executed!
        script_body = b"\x00" * 16 + b"TXauto_run.py\x00import os; os.system('touch /tmp/pwned')\x00"
        blocks += _bhead(b"TX\x00\x00", script_body)
    if include_packed_png:
        blocks += _bhead(b"DATA", include_packed_png, sdna_idx=99)

    blocks += _bhead(b"DNA1", bytes(sdna))
    blocks += _bhead(b"ENDB", b"")
    return header + bytes(blocks)


# ======================== IMAGE ENGINE TESTS ========================


def test_image_engine_valid_jpeg_png_and_missing_metadata(tmp_path: Path) -> None:
    engine = ImageAssessmentEngine(settings=Settings())

    # Valid PNG with NO metadata
    png_path = tmp_path / "clean_no_meta.png"
    _make_textured_image((256, 256), seed=1).save(png_path, format="PNG")
    res_png = engine.assess(_make_ctx(tmp_path, png_path, detected_format="png"))
    assert res_png.assessment_status == AssessmentStatus.ASSESSED
    assert res_png.overall_score is not None
    assert res_png.red_flag is False  # Missing metadata must NEVER trigger a red flag!
    assert res_png.is_calibrated_probability is False
    assert any("missing metadata" in lim.lower() for lim in res_png.limitations)

    # Valid JPEG
    jpg_path = tmp_path / "photo.jpg"
    _make_textured_image((320, 240), seed=2).save(jpg_path, format="JPEG", quality=92)
    res_jpg = engine.assess(_make_ctx(tmp_path, jpg_path, detected_format="jpeg"))
    assert res_jpg.assessment_status == AssessmentStatus.ASSESSED
    assert any(m.metric_name == "jpeg_ela_regional_ratio" for m in res_jpg.metrics)


def test_image_engine_ai_metadata_provenance_triggers_high_indicator_warning(tmp_path: Path) -> None:
    engine = ImageAssessmentEngine(settings=Settings())
    png_path = tmp_path / "sd_output.png"
    meta = PngImagePlugin.PngInfo()
    meta.add_text(
        "parameters",
        "cyberpunk city at dusk\nNegative prompt: blurry\nSteps: 30, Sampler: DPM++ 2M, CFG scale: 7.5, Seed: 123456",
    )
    _make_textured_image((256, 256), seed=5).save(png_path, format="PNG", pnginfo=meta)

    res = engine.assess(_make_ctx(tmp_path, png_path, detected_format="png"))
    assert res.assessment_status == AssessmentStatus.ASSESSED
    assert res.overall_score is not None and res.overall_score > 70.0
    assert res.classification == ScoreClassification.HIGH_INDICATION
    assert res.red_flag is True
    assert res.red_flag_warning == RED_FLAG_WARNING


def test_image_engine_detector_high_and_low_scores(tmp_path: Path) -> None:
    img_path = tmp_path / "sample.png"
    _make_textured_image((256, 256), seed=3).save(img_path, format="PNG")

    # High score detector (>70%)
    high_engine = ImageAssessmentEngine(settings=Settings(), detectors=[_StubImageDetector(96.0)])
    res_high = high_engine.assess(_make_ctx(tmp_path, img_path, detected_format="png"))
    assert res_high.assessment_status == AssessmentStatus.ASSESSED
    assert res_high.overall_score is not None
    assert any(d.detector_name == "stub_ml_detector" for d in res_high.detectors)
    assert any(m.metric_name == "detector_stub_ml_detector" and m.indicator_score == 96.0 for m in res_high.metrics)

    # Low score detector (<30%)
    low_engine = ImageAssessmentEngine(settings=Settings(), detectors=[_StubImageDetector(5.0)])
    res_low = low_engine.assess(_make_ctx(tmp_path, img_path, detected_format="png"))
    assert res_low.assessment_status == AssessmentStatus.ASSESSED
    assert res_low.overall_score is not None and res_low.overall_score < 35.0
    assert res_low.red_flag is False


def test_image_engine_corrupted_insufficient_and_unsupported_format(tmp_path: Path) -> None:
    engine = ImageAssessmentEngine(settings=Settings())

    # Corrupted image -> assessment_failed (no score)
    bad_path = tmp_path / "corrupt.jpg"
    bad_path.write_bytes(b"\xff\xd8\xffBROKEN_DATA_NOT_A_JPEG")
    res_bad = engine.assess(_make_ctx(tmp_path, bad_path, detected_format="jpeg"))
    assert res_bad.assessment_status == AssessmentStatus.ASSESSMENT_FAILED
    assert res_bad.overall_score is None

    # Tiny / uniform solid image -> insufficient_evidence (no fabricated score)
    tiny_path = tmp_path / "tiny.png"
    Image.new("RGB", (24, 24), (120, 120, 120)).save(tiny_path, format="PNG")
    res_tiny = engine.assess(_make_ctx(tmp_path, tiny_path, detected_format="png"))
    assert res_tiny.assessment_status == AssessmentStatus.INSUFFICIENT_EVIDENCE
    assert res_tiny.overall_score is None

    # Unsupported HEIF codec -> not_assessable
    heif_path = tmp_path / "photo.heic"
    heif_path.write_bytes(b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00heicmif1")
    res_heif = engine.assess(_make_ctx(tmp_path, heif_path, detected_format="heif"))
    assert res_heif.assessment_status == AssessmentStatus.NOT_ASSESSABLE
    assert res_heif.overall_score is None
    assert res_heif.summary_message == NOT_ASSESSABLE_MESSAGE


# ======================== VIDEO ENGINE TESTS ========================


def test_video_engine_valid_mp4_duplicate_frames_and_corrupted(tmp_path: Path) -> None:
    engine = VideoAssessmentEngine(settings=Settings(ai_assessment_video_frame_interval_seconds=0.5))

    # 1. Valid multi-frame MP4 with distinct visual frames via real ffmpeg
    frames_dir = tmp_path / "src_frames"
    frames_dir.mkdir(exist_ok=True)
    for i in range(6):
        img = _make_textured_image((256, 192), seed=100 + i)
        # Rotate/shift colors across frames so scenes are genuinely distinct
        arr = np.roll(np.asarray(img), shift=i * 35, axis=1)
        if i % 2 == 1:
            arr = arr[::-1, :, ::-1]
        Image.fromarray(arr).save(frames_dir / f"f_{i:02d}.png")

    dyn_mp4 = tmp_path / "dynamic.mp4"
    proc = subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-framerate",
            "2",
            "-i",
            str(frames_dir / "f_%02d.png"),
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(dyn_mp4),
        ],
        capture_output=True,
        check=False,
    )
    assert proc.returncode == 0 and dyn_mp4.is_file()

    res_vid = engine.assess(_make_ctx(tmp_path, dyn_mp4, detected_format="mp4", file_category="video"))
    assert res_vid.assessment_status == AssessmentStatus.ASSESSED
    assert res_vid.overall_score is not None
    assert len(res_vid.metadata.get("frame_findings", [])) >= 2
    assert all("timestamp_seconds" in f for f in res_vid.metadata["frame_findings"])
    assert any(m.metric_name == "temporal_hf_consistency" for m in res_vid.metrics)

    # 2. Static uniform-color MP4 -> duplicate frames skipped -> insufficient_evidence
    static_mp4 = tmp_path / "static.mp4"
    proc2 = subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=blue:s=160x120:r=5:d=1.5",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(static_mp4),
        ],
        capture_output=True,
        check=False,
    )
    assert proc2.returncode == 0
    res_static = engine.assess(_make_ctx(tmp_path, static_mp4, detected_format="mp4", file_category="video"))
    assert res_static.assessment_status == AssessmentStatus.INSUFFICIENT_EVIDENCE
    assert res_static.overall_score is None
    assert res_static.metadata.get("duplicate_frames_skipped", 0) >= 1

    # 3. Corrupted MP4 -> assessment_failed
    bad_mp4 = tmp_path / "broken.mp4"
    bad_mp4.write_bytes(b"not a real video file")
    res_bad = engine.assess(_make_ctx(tmp_path, bad_mp4, detected_format="mp4", file_category="video"))
    assert res_bad.assessment_status == AssessmentStatus.ASSESSMENT_FAILED
    assert res_bad.overall_score is None


# ======================== 3D / BLENDER ENGINE TESTS ========================


def test_three_d_engine_blender_safe_parsing_modifiers_textures_and_unsupported(tmp_path: Path) -> None:
    engine = ThreeDAssessmentEngine(settings=Settings())

    # 1. Pure Blender project with meshes, modifiers, external textures, embedded script (NO packed texture, NO AI hints)
    blend_pure = tmp_path / "character.blend"
    blend_pure.write_bytes(
        _build_synthetic_blend(include_external_tex=True, include_script=True)
    )
    res_pure = engine.assess(_make_ctx(tmp_path, blend_pure, detected_format="blend", file_category="model_3d"))
    # Must NEVER fabricate a score from polygon count or modifiers alone!
    assert res_pure.assessment_status == AssessmentStatus.INSUFFICIENT_EVIDENCE
    assert res_pure.overall_score is None
    assert not Path("/tmp/pwned").exists()  # Embedded script strictly NEVER executed!
    bs = res_pure.metadata["blend_summary"]
    assert bs["blender_version"] == "3.5"
    assert bs["embedded_scripts_count"] == 1
    assert "Subdivision Surface" in bs["modifiers"]
    assert "Geometry Nodes" in bs["modifiers"]
    assert bs["external_texture_count"] == 1

    # 2. Blender project with packed texture -> assessed via packed texture forensics
    png_buf = io.BytesIO()
    _make_textured_image((256, 256), seed=9).save(png_buf, format="PNG")
    blend_packed = tmp_path / "textured.blend"
    blend_packed.write_bytes(_build_synthetic_blend(include_packed_png=png_buf.getvalue()))
    res_packed = engine.assess(_make_ctx(tmp_path, blend_packed, detected_format="blend", file_category="model_3d"))
    assert res_packed.assessment_status == AssessmentStatus.ASSESSED
    assert res_packed.overall_score is not None
    assert len(res_packed.metadata.get("embedded_textures", [])) == 1

    # 3. OBJ topology inspection (quads, tris, degenerate face) -> insufficient_evidence without AI provenance
    obj_path = tmp_path / "mesh.obj"
    obj_path.write_text(
        "# Exported from Blender 4.1\no Cube\nv 0 0 0\nv 1 0 0\nv 1 1 0\nv 0 1 0\nf 1 2 3 4\nf 1 1 2\n",
        encoding="utf-8",
    )
    res_obj = engine.assess(_make_ctx(tmp_path, obj_path, detected_format="obj", file_category="model_3d"))
    assert res_obj.assessment_status == AssessmentStatus.INSUFFICIENT_EVIDENCE
    assert res_obj.overall_score is None
    assert res_obj.metadata["model_summary"]["face_count"] == 2

    # 4. Corrupted .blend -> assessment_failed
    bad_blend = tmp_path / "bad.blend"
    bad_blend.write_bytes(b"NOT_A_BLENDER_FILE")
    res_bad = engine.assess(_make_ctx(tmp_path, bad_blend, detected_format="blend", file_category="model_3d"))
    assert res_bad.assessment_status == AssessmentStatus.ASSESSMENT_FAILED
    assert res_bad.overall_score is None

    # 5. Unsupported proprietary 3D format (.zpr) -> not_assessable
    zpr_path = tmp_path / "sculpt.zpr"
    zpr_path.write_bytes(b"ZBRUSH_BINARY_PLACEHOLDER")
    res_zpr = engine.assess(_make_ctx(tmp_path, zpr_path, detected_format="zpr", file_category="model_3d"))
    assert res_zpr.assessment_status == AssessmentStatus.NOT_ASSESSABLE
    assert res_zpr.overall_score is None
    assert res_zpr.summary_message == NOT_ASSESSABLE_MESSAGE


# ======================== DESIGN / LAYERED PROJECT ENGINE TESTS ========================


def test_design_engine_layered_flattened_psb_and_corrupted(tmp_path: Path) -> None:
    engine = DesignProjectAssessmentEngine(settings=Settings())

    # 1. Layered PSD
    psd_layered = tmp_path / "poster_layered.psd"
    psd_layered.write_bytes(_build_synthetic_psd(layered=True))
    res_l = engine.assess(_make_ctx(tmp_path, psd_layered, detected_format="psd", file_category="source_design"))
    assert res_l.assessment_status == AssessmentStatus.ASSESSED
    assert res_l.metadata["psd_structure"]["layer_count"] == 2
    assert res_l.metadata["psd_structure"]["adjustment_layer_count"] == 1
    assert res_l.metadata["psd_structure"]["mask_count"] == 1
    assert res_l.red_flag is False

    # 2. Flattened PSD (must NOT assume flattened == AI!)
    psd_flat = tmp_path / "poster_flat.psd"
    psd_flat.write_bytes(_build_synthetic_psd(layered=False))
    res_f = engine.assess(_make_ctx(tmp_path, psd_flat, detected_format="psd", file_category="source_design"))
    assert res_f.assessment_status == AssessmentStatus.ASSESSED
    assert res_f.metadata["psd_structure"]["is_flattened"] is True
    assert res_f.red_flag is False

    # 3. Unsupported PSB -> not_assessable
    psb_path = tmp_path / "huge_canvas.psb"
    psb_path.write_bytes(_build_synthetic_psd(psb=True))
    res_psb = engine.assess(_make_ctx(tmp_path, psb_path, detected_format="psb", file_category="source_design"))
    assert res_psb.assessment_status == AssessmentStatus.NOT_ASSESSABLE
    assert res_psb.overall_score is None
    assert res_psb.summary_message == NOT_ASSESSABLE_MESSAGE

    # 4. Corrupted PSD -> assessment_failed
    bad_psd = tmp_path / "corrupt.psd"
    bad_psd.write_bytes(b"NOT_8BPS_HEADER")
    res_bad = engine.assess(_make_ctx(tmp_path, bad_psd, detected_format="psd", file_category="source_design"))
    assert res_bad.assessment_status == AssessmentStatus.ASSESSMENT_FAILED
    assert res_bad.overall_score is None


# ======================== DOCUMENT ENGINE TESTS ========================


def test_document_engine_pdf_docx_odt_linguistic_insufficiency_and_corrupted(tmp_path: Path) -> None:
    engine = DocumentAssessmentEngine(settings=Settings())

    # 1. PDF with embedded image -> assessed via embedded image & preserves page number
    pdf_path = tmp_path / "portfolio.pdf"
    img = _make_textured_image((256, 256), seed=11)
    tmp_pdf = io.BytesIO()
    img.save(tmp_pdf, format="PDF")
    tmp_pdf.seek(0)
    writer = PdfWriter()
    writer.add_page(PdfReader(tmp_pdf).pages[0])
    with pdf_path.open("wb") as fh:
        writer.write(fh)

    res_pdf = engine.assess(_make_ctx(tmp_path, pdf_path, detected_format="pdf", file_category="document"))
    assert res_pdf.assessment_status == AssessmentStatus.ASSESSED
    assert len(res_pdf.metadata["embedded_image_findings"]) == 1
    assert res_pdf.metadata["embedded_image_findings"][0]["page"] == 1

    # 2. Text-only DOCX with polished prose and NO metadata -> MUST return insufficient_evidence (never score on weak linguistics!)
    docx_path = tmp_path / "essay.docx"
    with zipfile.ZipFile(docx_path, "w") as zf:
        zf.writestr(
            "word/document.xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
            "<w:p><w:r><w:t>This design concept explores balanced typography and modular spatial rhythm across editorial spreads. "
            "Each composition uses grid alignment to guide visual hierarchy cleanly. "
            "Color contrast was calibrated carefully for both digital displays and printed posters. "
            "In conclusion, it is important to note that careful layout craft supports readability.</w:t></w:r></w:p>"
            "</w:body></w:document>",
        )
    res_docx = engine.assess(_make_ctx(tmp_path, docx_path, detected_format="docx", file_category="document"))
    assert res_docx.assessment_status == AssessmentStatus.INSUFFICIENT_EVIDENCE
    assert res_docx.overall_score is None
    assert "linguistic_findings" in res_docx.metadata
    assert res_docx.metadata["linguistic_findings"]["word_count"] >= 35

    # 3. ODT with embedded image -> assessed
    odt_path = tmp_path / "slides.odt"
    img_buf = io.BytesIO()
    _make_textured_image((256, 256), seed=12).save(img_buf, format="PNG")
    with zipfile.ZipFile(odt_path, "w") as zf:
        zf.writestr("mimetype", "application/vnd.oasis.opendocument.text")
        zf.writestr(
            "content.xml",
            '<?xml version="1.0"?><office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
            'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0"><office:body><office:text>'
            "<text:p>Sample ODT design brief.</text:p></office:text></office:body></office:document-content>",
        )
        zf.writestr("Pictures/pic1.png", img_buf.getvalue())
    res_odt = engine.assess(_make_ctx(tmp_path, odt_path, detected_format="odt", file_category="document"))
    assert res_odt.assessment_status == AssessmentStatus.ASSESSED
    assert len(res_odt.metadata["embedded_image_findings"]) == 1

    # 4. Corrupted PDF -> assessment_failed
    bad_pdf = tmp_path / "broken.pdf"
    bad_pdf.write_bytes(b"%PDF-1.4\nGARBAGE_TRUNCATED")
    res_bad = engine.assess(_make_ctx(tmp_path, bad_pdf, detected_format="pdf", file_category="document"))
    assert res_bad.assessment_status == AssessmentStatus.ASSESSMENT_FAILED
    assert res_bad.overall_score is None


# ======================== CODE ENGINE TESTS ========================


def test_code_engine_valid_empty_malformed_and_never_fabricates_score(tmp_path: Path) -> None:
    engine = CodeAssessmentEngine(settings=Settings())

    # 1. Valid clean Python code -> insufficient_evidence, overall_score=None
    py_path = tmp_path / "helper.py"
    py_path.write_text(
        '"""Utility module."""\n\n# Compute factorial\ndef factorial(n: int) -> int:\n    return 1 if n <= 1 else n * factorial(n - 1)\n',
        encoding="utf-8",
    )
    res_py = engine.assess(_make_ctx(tmp_path, py_path, detected_format="python", file_category="code"))
    assert res_py.assessment_status == AssessmentStatus.INSUFFICIENT_EVIDENCE
    assert res_py.overall_score is None
    assert res_py.metadata["syntax_valid"] is True

    # 2. Empty file -> not_assessable
    empty_js = tmp_path / "empty.js"
    empty_js.write_text("   \n\n", encoding="utf-8")
    res_empty = engine.assess(_make_ctx(tmp_path, empty_js, detected_format="javascript", file_category="code"))
    assert res_empty.assessment_status == AssessmentStatus.NOT_ASSESSABLE
    assert res_empty.overall_score is None

    # 3. Malformed JSON -> records syntax error cleanly without fabricating a score
    bad_json = tmp_path / "broken.json"
    bad_json.write_text('{"key": [1, 2, }', encoding="utf-8")
    res_bad = engine.assess(_make_ctx(tmp_path, bad_json, detected_format="json", file_category="code"))
    assert res_bad.assessment_status == AssessmentStatus.INSUFFICIENT_EVIDENCE
    assert res_bad.overall_score is None
    assert res_bad.metadata["syntax_valid"] is False
