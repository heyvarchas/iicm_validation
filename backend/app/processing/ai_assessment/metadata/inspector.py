from dataclasses import dataclass, field
import json
from pathlib import Path
import re
from typing import Any

from PIL import ExifTags, Image

from app.processing.ai_assessment.provenance.c2pa import (
    ProvenanceInspectionResult,
    inspect_c2pa_and_iptc_bytes,
)

# Software tags known to be generative AI pipelines (matched case-insensitively on metadata values)
KNOWN_AI_SOFTWARE_SIGNATURES: tuple[tuple[str, str], ...] = (
    ("automatic1111", "AUTOMATIC1111 Stable Diffusion WebUI"),
    ("stable diffusion", "Stable Diffusion"),
    ("comfyui", "ComfyUI"),
    ("midjourney", "Midjourney"),
    ("dall-e", "OpenAI DALL-E"),
    ("dall·e", "OpenAI DALL-E"),
    ("adobe firefly", "Adobe Firefly"),
    ("novelai", "NovelAI"),
    ("invokeai", "InvokeAI"),
    ("dreamstudio", "Stability AI DreamStudio"),
    ("leonardo.ai", "Leonardo.Ai"),
    ("ideogram", "Ideogram"),
    ("playground ai", "Playground AI"),
    ("flux.1", "Black Forest Labs FLUX"),
    ("bing image creator", "Bing Image Creator"),
    ("meshy", "Meshy AI 3D"),
    ("tripo3d", "Tripo3D AI"),
    ("tripo ai", "Tripo AI 3D"),
    ("luma genie", "Luma Genie 3D"),
    ("hyper3d", "Hyper3D Rodin"),
    ("rodin gen", "Hyper3D Rodin"),
    ("hunyuan3d", "Hunyuan3D"),
    ("runway gen-", "Runway Gen"),
    ("kling ai", "Kling AI"),
    ("pika labs", "Pika Labs"),
    ("sora", "OpenAI Sora"),
)

# Standard human-used creative applications (recorded strictly as observational context, NEVER proof)
KNOWN_CONVENTIONAL_EDITORS: tuple[str, ...] = (
    "adobe photoshop",
    "adobe illustrator",
    "adobe premiere",
    "adobe after effects",
    "adobe indesign",
    "gimp",
    "krita",
    "blender",
    "inkscape",
    "figma",
    "cinema 4d",
    "maya",
    "zbrush",
    "procreate",
    "affinity",
    "davinci resolve",
    "libreoffice",
    "microsoft word",
    "ffmpeg",
    "lavf",
)

_SD_PARAMS_RE = re.compile(
    r"(?:Steps:\s*\d+.*Sampler:|CFG scale:\s*[\d.]+.*Seed:\s*\d+|Negative prompt:)",
    re.IGNORECASE | re.DOTALL,
)

_XMP_PACKET_RE = re.compile(rb"<x:xmpmeta[^>]*>.*?</x:xmpmeta>", re.DOTALL | re.IGNORECASE)
_XMP_CREATOR_TOOL_RE = re.compile(
    r"(?:xmp:CreatorTool|tiff:Software|pdf:Producer|photoshop:CreatorTool)[^>]*>([^<]+)<",
    re.IGNORECASE,
)
_XMP_ATTR_TOOL_RE = re.compile(
    r'(?:xmp:CreatorTool|tiff:Software)="([^"]+)"',
    re.IGNORECASE,
)


@dataclass
class MetadataInspectionResult:
    """Comprehensive read-only metadata & provenance inspection output."""

    has_exif: bool = False
    exif_summary: dict[str, str] = field(default_factory=dict)
    software_tags: list[str] = field(default_factory=list)
    timestamps: dict[str, str] = field(default_factory=dict)
    has_icc_profile: bool = False
    icc_profile_size_bytes: int = 0
    has_xmp: bool = False
    xmp_creator_tools: list[str] = field(default_factory=list)
    png_text_keys: list[str] = field(default_factory=list)
    provenance: ProvenanceInspectionResult = field(default_factory=ProvenanceInspectionResult)
    ai_metadata_indicators: list[str] = field(default_factory=list)
    conventional_editor_tags: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def has_direct_ai_provenance(self) -> bool:
        return bool(self.ai_metadata_indicators or self.provenance.has_direct_ai_provenance)


def detect_ai_markers_in_text(text: str, *, source_label: str) -> list[str]:
    """Scan a metadata text value for known generative-AI tool signatures or diffusion parameter blocks."""
    if not text:
        return []
    hits: list[str] = []
    lower = text.lower()
    for token, label in KNOWN_AI_SOFTWARE_SIGNATURES:
        if token in lower:
            msg = f"{source_label} contains generative-AI identifier '{label}'"
            if msg not in hits:
                hits.append(msg)
    if _SD_PARAMS_RE.search(text):
        msg = f"{source_label} contains Stable Diffusion generation parameter block (Steps/Sampler/CFG/Seed)"
        if msg not in hits:
            hits.append(msg)
    return hits


def detect_conventional_editors(tags: list[str]) -> list[str]:
    found: list[str] = []
    for tag in tags:
        lower = tag.lower()
        for editor in KNOWN_CONVENTIONAL_EDITORS:
            if editor in lower and tag not in found:
                found.append(tag)
                break
    return found


def extract_xmp_info(raw_bytes: bytes) -> tuple[bool, list[str], list[str]]:
    """Extract XMP packet presence, creator tools, and any generative-AI markers from raw bytes."""
    if not raw_bytes:
        return False, [], []
    match = _XMP_PACKET_RE.search(raw_bytes[: 4 * 1024 * 1024])
    if not match:
        return False, [], []

    xmp_text = match.group(0).decode("utf-8", errors="ignore")
    tools: list[str] = []
    for regex in (_XMP_CREATOR_TOOL_RE, _XMP_ATTR_TOOL_RE):
        for m in regex.finditer(xmp_text):
            val = m.group(1).strip()
            if val and val not in tools:
                tools.append(val)

    ai_hits = detect_ai_markers_in_text(xmp_text, source_label="XMP packet")
    return True, tools, ai_hits


def inspect_image_metadata(file_path: Path, pil_image: Image.Image) -> MetadataInspectionResult:
    """
    Inspect EXIF, PNG text chunks, JPEG comments, ICC profile, XMP packet, and
    C2PA/IPTC provenance on a decoded image.

    Important policy enforced:
    - Missing metadata is NEVER treated as an AI-generation indicator.
    - Conventional software tags are recorded strictly as neutral context.
    """
    result = MetadataInspectionResult()

    try:
        raw_bytes = file_path.read_bytes()
    except OSError:
        raw_bytes = b""

    # 1. EXIF extraction
    try:
        exif = pil_image.getexif()
        if exif:
            result.has_exif = True
            for tag_id, value in exif.items():
                tag_name = str(ExifTags.TAGS.get(tag_id, tag_id))
                val_str = str(value).strip()
                if not val_str:
                    continue
                if len(val_str) > 300:
                    val_str = val_str[:300] + "…"
                if tag_name in (
                    "Make",
                    "Model",
                    "Software",
                    "Artist",
                    "Copyright",
                    "ImageDescription",
                    "UserComment",
                    "ProcessingSoftware",
                    "HostComputer",
                ):
                    result.exif_summary[tag_name] = val_str
                if tag_name in ("Software", "ProcessingSoftware"):
                    if val_str not in result.software_tags:
                        result.software_tags.append(val_str)
                if tag_name in ("DateTime", "DateTimeOriginal", "DateTimeDigitized"):
                    result.timestamps[tag_name] = val_str
                for hit in detect_ai_markers_in_text(val_str, source_label=f"EXIF.{tag_name}"):
                    if hit not in result.ai_metadata_indicators:
                        result.ai_metadata_indicators.append(hit)
    except Exception:
        pass

    # 2. ICC profile
    icc = pil_image.info.get("icc_profile")
    if isinstance(icc, (bytes, bytearray)) and len(icc) > 0:
        result.has_icc_profile = True
        result.icc_profile_size_bytes = len(icc)

    # 3. PNG text chunks / Pillow info dict (parameters, prompt, workflow, comment, software)
    for key, val in (pil_image.info or {}).items():
        key_str = str(key)
        if key_str in ("icc_profile", "exif", "dpi", "jfif", "jfif_version", "jfif_unit", "jfif_density", "progression", "gamma", "transparency", "background"):
            continue
        if isinstance(val, bytes):
            try:
                text_val = val.decode("utf-8", errors="ignore").strip()
            except Exception:
                continue
        elif isinstance(val, str):
            text_val = val.strip()
        else:
            continue

        if not text_val:
            continue

        result.png_text_keys.append(key_str)

        if key_str.lower() in ("software", "source", "creator", "author"):
            if text_val[:120] not in result.software_tags:
                result.software_tags.append(text_val[:120])

        # Specific ComfyUI JSON workflow/prompt chunk check
        if key_str.lower() in ("workflow", "prompt") and text_val.startswith("{"):
            try:
                parsed = json.loads(text_val)
                if isinstance(parsed, dict) and (
                    "nodes" in parsed
                    or any(
                        isinstance(v, dict) and "class_type" in v
                        for v in parsed.values()
                    )
                ):
                    msg = f"Image text chunk '{key_str}' contains a ComfyUI node graph/prompt JSON payload"
                    if msg not in result.ai_metadata_indicators:
                        result.ai_metadata_indicators.append(msg)
            except Exception:
                pass

        for hit in detect_ai_markers_in_text(text_val, source_label=f"Image chunk '{key_str}'"):
            if hit not in result.ai_metadata_indicators:
                result.ai_metadata_indicators.append(hit)

    # 4. XMP & C2PA / IPTC provenance
    has_xmp, xmp_tools, xmp_ai_hits = extract_xmp_info(raw_bytes)
    result.has_xmp = has_xmp
    result.xmp_creator_tools = xmp_tools
    for tool in xmp_tools:
        if tool not in result.software_tags:
            result.software_tags.append(tool)
    for hit in xmp_ai_hits:
        if hit not in result.ai_metadata_indicators:
            result.ai_metadata_indicators.append(hit)

    result.provenance = inspect_c2pa_and_iptc_bytes(raw_bytes)
    for assertion in result.provenance.c2pa_ai_assertions:
        if assertion not in result.ai_metadata_indicators:
            result.ai_metadata_indicators.append(assertion)
    for iptc in result.provenance.iptc_digital_source_types:
        if iptc not in result.ai_metadata_indicators:
            result.ai_metadata_indicators.append(iptc)

    # 5. Neutral observations
    result.conventional_editor_tags = detect_conventional_editors(result.software_tags)
    if not result.has_exif and not result.has_xmp and not result.png_text_keys:
        result.notes.append(
            "No EXIF, XMP, or embedded text metadata found. Missing metadata is common after "
            "exports or web re-encoding and is NOT treated as evidence of AI generation."
        )
    if result.conventional_editor_tags:
        result.notes.append(
            f"Conventional software tags observed ({', '.join(result.conventional_editor_tags[:4])}). "
            "Presence of an editor tag does not prove human authorship or exclude AI assistance."
        )
    result.notes.extend(result.provenance.notes)
    return result
