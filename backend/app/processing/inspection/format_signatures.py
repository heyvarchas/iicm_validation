from dataclasses import dataclass
from pathlib import Path
import gzip
import json
import zipfile

try:
    import magic  # type: ignore[import-untyped]
except ImportError:  # pragma: no cover
    magic = None  # type: ignore[assignment]


@dataclass(frozen=True)
class FormatInfo:
    canonical_format: str
    canonical_extension: str
    category: str
    equivalent_extensions: frozenset[str]


# Canonical format catalog mapping format name -> metadata & valid extensions
FORMAT_CATALOG: dict[str, FormatInfo] = {
    # Images
    "jpeg": FormatInfo("jpeg", ".jpeg", "image", frozenset({".jpeg", ".jpg", ".jpe"})),
    "png": FormatInfo("png", ".png", "image", frozenset({".png"})),
    "webp": FormatInfo("webp", ".webp", "image", frozenset({".webp"})),
    "bmp": FormatInfo("bmp", ".bmp", "image", frozenset({".bmp", ".dib"})),
    "tiff": FormatInfo("tiff", ".tiff", "image", frozenset({".tiff", ".tif"})),
    "gif": FormatInfo("gif", ".gif", "image", frozenset({".gif"})),
    "svg": FormatInfo("svg", ".svg", "image", frozenset({".svg"})),
    "heif": FormatInfo("heif", ".heic", "image", frozenset({".heic", ".heif"})),
    "avif": FormatInfo("avif", ".avif", "image", frozenset({".avif"})),
    # Design source files
    "psd": FormatInfo("psd", ".psd", "source_design", frozenset({".psd", ".psb"})),
    "ai": FormatInfo("ai", ".ai", "source_design", frozenset({".ai"})),
    "eps": FormatInfo("eps", ".eps", "source_design", frozenset({".eps"})),
    "xcf": FormatInfo("xcf", ".xcf", "source_design", frozenset({".xcf"})),
    "kra": FormatInfo("kra", ".kra", "source_design", frozenset({".kra"})),
    "fig": FormatInfo("fig", ".fig", "source_design", frozenset({".fig"})),
    "xd": FormatInfo("xd", ".xd", "source_design", frozenset({".xd"})),
    "indd": FormatInfo("indd", ".indd", "source_design", frozenset({".indd"})),
    # 3D models & scenes
    "blend": FormatInfo("blend", ".blend", "model_3d", frozenset({".blend"})),
    "fbx": FormatInfo("fbx", ".fbx", "model_3d", frozenset({".fbx"})),
    "glb": FormatInfo("glb", ".glb", "model_3d", frozenset({".glb"})),
    "gltf": FormatInfo("gltf", ".gltf", "model_3d", frozenset({".gltf"})),
    "obj": FormatInfo("obj", ".obj", "model_3d", frozenset({".obj"})),
    "stl": FormatInfo("stl", ".stl", "model_3d", frozenset({".stl"})),
    "zpr": FormatInfo("zpr", ".zpr", "model_3d", frozenset({".zpr"})),
    "ztl": FormatInfo("ztl", ".ztl", "model_3d", frozenset({".ztl"})),
    "c4d": FormatInfo("c4d", ".c4d", "model_3d", frozenset({".c4d"})),
    "ma": FormatInfo("ma", ".ma", "model_3d", frozenset({".ma"})),
    "mb": FormatInfo("mb", ".mb", "model_3d", frozenset({".mb"})),
    "nom": FormatInfo("nom", ".nom", "model_3d", frozenset({".nom"})),
    # Documents
    "pdf": FormatInfo("pdf", ".pdf", "document", frozenset({".pdf"})),
    "docx": FormatInfo("docx", ".docx", "document", frozenset({".docx"})),
    "doc": FormatInfo("doc", ".doc", "document", frozenset({".doc"})),
    "odt": FormatInfo("odt", ".odt", "document", frozenset({".odt"})),
    "rtf": FormatInfo("rtf", ".rtf", "document", frozenset({".rtf"})),
    "xlsx": FormatInfo("xlsx", ".xlsx", "document", frozenset({".xlsx"})),
    "pptx": FormatInfo("pptx", ".pptx", "document", frozenset({".pptx"})),
    "txt": FormatInfo("txt", ".txt", "text", frozenset({".txt", ".md", ".csv", ".json"})),
    # Video
    "mp4": FormatInfo("mp4", ".mp4", "video", frozenset({".mp4", ".m4v"})),
    "mov": FormatInfo("mov", ".mov", "video", frozenset({".mov", ".qt"})),
    "avi": FormatInfo("avi", ".avi", "video", frozenset({".avi"})),
    "mkv": FormatInfo("mkv", ".mkv", "video", frozenset({".mkv"})),
    "webm": FormatInfo("webm", ".webm", "video", frozenset({".webm"})),
    "mpeg": FormatInfo("mpeg", ".mpeg", "video", frozenset({".mpeg", ".mpg"})),
    "wmv": FormatInfo("wmv", ".wmv", "video", frozenset({".wmv"})),
    "flv": FormatInfo("flv", ".flv", "video", frozenset({".flv"})),
    # Audio
    "mp3": FormatInfo("mp3", ".mp3", "audio", frozenset({".mp3"})),
    "wav": FormatInfo("wav", ".wav", "audio", frozenset({".wav"})),
    "flac": FormatInfo("flac", ".flac", "audio", frozenset({".flac"})),
    "ogg": FormatInfo("ogg", ".ogg", "audio", frozenset({".ogg"})),
    "aac": FormatInfo("aac", ".aac", "audio", frozenset({".aac", ".m4a"})),
    # Archives
    "zip": FormatInfo("zip", ".zip", "archive", frozenset({".zip"})),
    "rar": FormatInfo("rar", ".rar", "archive", frozenset({".rar"})),
    "7z": FormatInfo("7z", ".7z", "archive", frozenset({".7z"})),
    "tar": FormatInfo("tar", ".tar", "archive", frozenset({".tar"})),
    "gzip": FormatInfo("gzip", ".gz", "archive", frozenset({".gz", ".tgz"})),
}

EXTENSION_TO_FORMAT: dict[str, str] = {}
for fmt_key, fmt_info in FORMAT_CATALOG.items():
    for ext in fmt_info.equivalent_extensions:
        EXTENSION_TO_FORMAT[ext] = fmt_key

MIME_TO_FORMAT: dict[str, str] = {
    "image/jpeg": "jpeg",
    "image/jpg": "jpeg",
    "image/png": "png",
    "image/webp": "webp",
    "image/bmp": "bmp",
    "image/x-ms-bmp": "bmp",
    "image/tiff": "tiff",
    "image/gif": "gif",
    "image/svg+xml": "svg",
    "image/heic": "heif",
    "image/heif": "heif",
    "image/avif": "avif",
    "image/vnd.adobe.photoshop": "psd",
    "application/x-photoshop": "psd",
    "application/postscript": "eps",
    "application/illustrator": "ai",
    "image/x-xcf": "xcf",
    "application/pdf": "pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "docx",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": "xlsx",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": "pptx",
    "application/msword": "doc",
    "application/vnd.oasis.opendocument.text": "odt",
    "application/rtf": "rtf",
    "text/rtf": "rtf",
    "text/plain": "txt",
    "text/markdown": "txt",
    "text/csv": "txt",
    "video/mp4": "mp4",
    "video/quicktime": "mov",
    "video/x-msvideo": "avi",
    "video/x-matroska": "mkv",
    "video/webm": "webm",
    "video/mpeg": "mpeg",
    "video/x-ms-wmv": "wmv",
    "video/x-flv": "flv",
    "audio/mpeg": "mp3",
    "audio/x-wav": "wav",
    "audio/wav": "wav",
    "audio/flac": "flac",
    "audio/ogg": "ogg",
    "audio/mp4": "aac",
    "application/zip": "zip",
    "application/x-zip-compressed": "zip",
    "application/x-rar": "rar",
    "application/vnd.rar": "rar",
    "application/x-7z-compressed": "7z",
    "application/x-tar": "tar",
    "application/gzip": "gzip",
}

ARCHIVE_FORMATS = frozenset({"zip", "rar", "7z", "tar", "gzip"})


def get_format_info(canonical_format: str) -> FormatInfo | None:
    return FORMAT_CATALOG.get(canonical_format)


def format_for_extension(extension: str) -> str | None:
    norm = extension.strip().lower()
    if norm and not norm.startswith("."):
        norm = f".{norm}"
    return EXTENSION_TO_FORMAT.get(norm)


def probe_magic(file_path: Path) -> tuple[str, str]:
    """Run libmagic to obtain MIME type and human-readable signature description."""
    if magic is None:
        return "application/octet-stream", "python-magic unavailable"
    try:
        mime_type = str(magic.from_file(str(file_path), mime=True) or "application/octet-stream")
        description = str(magic.from_file(str(file_path), mime=False) or "")
        return mime_type.strip().lower(), description.strip()
    except Exception as exc:
        return "application/octet-stream", f"libmagic error: {exc.__class__.__name__}"


def _inspect_zip_subtype(file_path: Path) -> str:
    """Distinguish generic ZIP archives from OOXML/ODF/Krita ZIP-based documents."""
    try:
        with zipfile.ZipFile(file_path, "r") as zf:
            names = set(zf.namelist())
            if "word/document.xml" in names:
                return "docx"
            if "xl/workbook.xml" in names:
                return "xlsx"
            if "ppt/presentation.xml" in names:
                return "pptx"
            if "mimetype" in names:
                try:
                    mt = zf.read("mimetype").decode("ascii", errors="ignore").strip()
                    if mt == "application/vnd.oasis.opendocument.text":
                        return "odt"
                    if mt == "application/x-krita":
                        return "kra"
                except Exception:
                    pass
    except Exception:
        pass
    return "zip"


def detect_format_by_signature(
    file_path: Path,
    *,
    original_extension: str,
    mime_type: str,
    magic_description: str,
) -> tuple[str, str]:
    """
    Determine canonical actual format and refined MIME type using magic bytes first,
    then libmagic MIME / description. Never trusts the filename extension blindly.
    """
    ext = original_extension.lower()
    try:
        with file_path.open("rb") as fh:
            head = fh.read(4096)
    except OSError:
        return "unknown", mime_type

    if not head:
        return "empty", "inode/x-empty"

    # 1. Exact binary magic headers (highest precision)
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png", "image/png"
    if head.startswith(b"\xff\xd8\xff"):
        return "jpeg", "image/jpeg"
    if head.startswith(b"RIFF") and len(head) >= 12:
        fourcc = head[8:12]
        if fourcc == b"WEBP":
            return "webp", "image/webp"
        if fourcc == b"AVI ":
            return "avi", "video/x-msvideo"
        if fourcc == b"WAVE":
            return "wav", "audio/wav"
    if head.startswith(b"BM") and (
        mime_type in ("image/bmp", "image/x-ms-bmp") or "bitmap" in magic_description.lower()
    ):
        return "bmp", "image/bmp"
    if head.startswith((b"II*\x00", b"MM\x00*")):
        return "tiff", "image/tiff"
    if head.startswith((b"GIF87a", b"GIF89a")):
        return "gif", "image/gif"
    if head.startswith(b"8BPS"):
        return "psd", "image/vnd.adobe.photoshop"
    if head.startswith(b"gimp xcf "):
        return "xcf", "image/x-xcf"
    if head.startswith(b"BLENDER"):
        return "blend", "application/x-blender"
    if head.startswith(b"\x1f\x8b"):
        # Check gzip-compressed Blender file
        try:
            with gzip.open(file_path, "rb") as gz:
                if gz.read(7) == b"BLENDER":
                    return "blend", "application/x-blender"
        except Exception:
            pass
    if head.startswith(b"Kaydara FBX Binary"):
        return "fbx", "application/octet-stream"
    if head.startswith(b"glTF"):
        return "glb", "model/gltf-binary"
    if head.startswith(b"%PDF-"):
        # Modern Adobe Illustrator .ai files embed PDF streams with Illustrator markers
        if ext == ".ai" and (
            b"Adobe Illustrator" in head
            or b"AIPrivateData" in head
            or b"/Creator (Adobe Illustrator" in head
        ):
            return "ai", "application/illustrator"
        return "pdf", "application/pdf"
    if head.startswith(b"%!PS-Adobe"):
        if ext == ".ai":
            return "ai", "application/illustrator"
        return "eps", "application/postscript"
    if head.startswith(b"{\\rtf"):
        return "rtf", "application/rtf"
    if head.startswith(b"Rar!\x1a\x07"):
        return "rar", "application/vnd.rar"
    if head.startswith(b"7z\xbc\xaf\x27\x1c"):
        return "7z", "application/x-7z-compressed"
    if head.startswith(b"PK\x03\x04") or head.startswith(b"PK\x05\x06"):
        subtype = _inspect_zip_subtype(file_path)
        if subtype == "docx":
            return "docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        if subtype == "xlsx":
            return "xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        if subtype == "pptx":
            return "pptx", "application/vnd.openxmlformats-officedocument.presentationml.presentation"
        if subtype == "odt":
            return "odt", "application/vnd.oasis.opendocument.text"
        if subtype == "kra":
            return "kra", "application/x-krita"
        return "zip", "application/zip"

    # ISO Base Media container (MP4 / MOV / HEIC / AVIF)
    if len(head) >= 12 and head[4:8] == b"ftyp":
        brand = head[8:12]
        if brand in (b"qt  ",):
            return "mov", "video/quicktime"
        if brand in (b"heic", b"heix", b"mif1", b"msf1"):
            return "heif", "image/heic"
        if brand in (b"avif", b"avis"):
            return "avif", "image/avif"
        if brand in (b"M4A ",):
            return "aac", "audio/mp4"
        return "mp4", "video/mp4"

    # EBML (Matroska / WebM)
    if head.startswith(b"\x1a\x45\xdf\xa3"):
        if b"webm" in head[:128].lower():
            return "webm", "video/webm"
        return "mkv", "video/x-matroska"

    if head.startswith(b"FLV\x01"):
        return "flv", "video/x-flv"
    if head.startswith(b"fLaC"):
        return "flac", "audio/flac"
    if head.startswith(b"OggS"):
        return "ogg", "audio/ogg"
    if head.startswith(b"ID3") or (len(head) >= 2 and head[0] == 0xFF and (head[1] & 0xE0) == 0xE0):
        if mime_type in ("audio/mpeg", "application/octet-stream") and (
            "mpeg" in magic_description.lower() or "id3" in magic_description.lower()
        ):
            return "mp3", "audio/mpeg"

    # 2. Check text-based structured formats (SVG, OBJ, glTF, plain text)
    if mime_type in MIME_TO_FORMAT:
        detected = MIME_TO_FORMAT[mime_type]
        if detected == "txt":
            # Guard against libmagic misclassifying arbitrary non-UTF8 binary data as text/plain
            if b"\x00" in head:
                return "unknown", "application/octet-stream"
            try:
                decoded_head = head[:2048].decode("utf-8")
            except UnicodeDecodeError:
                if ext not in (".txt", ".md", ".csv", ".json", ".obj", ".stl", ".svg", ".gltf"):
                    return "unknown", "application/octet-stream"
                decoded_head = head[:2048].decode("utf-8", errors="ignore")

            lower_head = decoded_head.lstrip()
            if "<svg" in lower_head.lower():
                return "svg", "image/svg+xml"
            if ext == ".obj" and any(
                line.startswith(("v ", "vn ", "vt ", "f ", "# "))
                for line in lower_head.splitlines()[:25]
            ):
                return "obj", "text/plain"
            if ext == ".gltf" and lower_head.startswith("{"):
                try:
                    parsed = json.loads(file_path.read_text(encoding="utf-8", errors="ignore"))
                    if isinstance(parsed, dict) and "asset" in parsed:
                        return "gltf", "model/gltf+json"
                except Exception:
                    pass
            if ext == ".stl" and lower_head.lower().startswith("solid"):
                return "stl", "model/stl"
        return detected, mime_type

    # 3. Fallback to libmagic text descriptions for formats with generic MIME
    desc_lower = magic_description.lower()
    if "svg" in desc_lower:
        return "svg", "image/svg+xml"
    if "photoshop" in desc_lower:
        return "psd", "image/vnd.adobe.photoshop"
    if "matroska" in desc_lower:
        return "mkv", "video/x-matroska"
    if "webm" in desc_lower:
        return "webm", "video/webm"
    if "mp4" in desc_lower or "iso media" in desc_lower:
        return "mp4", "video/mp4"
    if "quicktime" in desc_lower:
        return "mov", "video/quicktime"
    if "microsoft word" in desc_lower or "composite document file v2" in desc_lower:
        if ext == ".doc":
            return "doc", "application/msword"

    return "unknown", mime_type
