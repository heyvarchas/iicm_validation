import hashlib
import io

from PIL import Image, ImageOps


def compute_bytes_sha256(data: bytes) -> str:
    """Compute hex SHA-256 digest for raw bytes."""
    return hashlib.sha256(data).hexdigest()


def compute_dhash(img: Image.Image, hash_size: int = 8) -> str:
    """
    Compute a deterministic 64-bit difference hash (dHash) using Pillow.

    Downsamples the EXIF-transposed grayscale image to (hash_size + 1, hash_size)
    and compares horizontal adjacent pixels, yielding a 16-character hex string
    robust to resolution scaling and mild compression differences.
    """
    working = ImageOps.exif_transpose(img).convert("L")
    resized = working.resize((hash_size + 1, hash_size), Image.Resampling.LANCZOS)
    pixels = list(resized.getdata())
    bits = 0
    for row in range(hash_size):
        row_offset = row * (hash_size + 1)
        for col in range(hash_size):
            left = pixels[row_offset + col]
            right = pixels[row_offset + col + 1]
            bits = (bits << 1) | (1 if left > right else 0)
    hex_len = (hash_size * hash_size) // 4
    return f"{bits:0{hex_len}x}"


def hamming_distance(hash_a: str, hash_b: str) -> int:
    """Compute exact bit-level Hamming distance between two hex perceptual hashes."""
    if not hash_a or not hash_b or len(hash_a) != len(hash_b):
        raise ValueError("Perceptual hashes must be non-empty hex strings of equal length.")
    return (int(hash_a, 16) ^ int(hash_b, 16)).bit_count()


def decode_and_fingerprint_image(
    raw_bytes: bytes,
) -> tuple[Image.Image, dict]:
    """
    Decode raw image bytes with Pillow, validate pixel readability, and compute
    dimensions, canonical format, MIME type, SHA-256, and 64-bit dHash.
    Returns (loaded RGB/RGBA PIL Image, metadata dict). Caller should close the image.
    """
    if not raw_bytes:
        raise ValueError("Empty image payload.")

    with Image.open(io.BytesIO(raw_bytes)) as probe:
        probe.verify()

    img = Image.open(io.BytesIO(raw_bytes))
    img.load()
    pillow_format = (img.format or "PNG").upper()
    transposed = ImageOps.exif_transpose(img)
    if transposed is not img:
        img.close()
        img = transposed

    dhash = compute_dhash(img)
    sha256 = compute_bytes_sha256(raw_bytes)
    fmt_lower = pillow_format.lower()
    if fmt_lower == "jpg":
        fmt_lower = "jpeg"

    mime_map = {
        "jpeg": "image/jpeg",
        "png": "image/png",
        "webp": "image/webp",
        "bmp": "image/bmp",
        "tiff": "image/tiff",
        "gif": "image/gif",
        "heif": "image/heif",
        "avif": "image/avif",
        "psd": "image/vnd.adobe.photoshop",
    }

    info = {
        "width": img.width,
        "height": img.height,
        "image_format": fmt_lower,
        "mime_type": mime_map.get(fmt_lower, f"image/{fmt_lower}"),
        "size_bytes": len(raw_bytes),
        "sha256": sha256,
        "perceptual_hash": dhash,
        "color_mode": img.mode,
    }
    return img, info


def render_thumbnail_jpeg(img: Image.Image, max_dim: int = 256) -> bytes:
    """Render a compact JPEG thumbnail (max 256px) for UI previews."""
    thumb = img.copy()
    thumb.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
    if thumb.mode in ("RGBA", "LA", "P"):
        rgba = thumb.convert("RGBA")
        bg = Image.new("RGB", rgba.size, (24, 28, 36))
        bg.paste(rgba, mask=rgba.split()[-1])
        thumb = bg
    elif thumb.mode != "RGB":
        thumb = thumb.convert("RGB")
    buf = io.BytesIO()
    thumb.save(buf, format="JPEG", quality=82, optimize=True)
    return buf.getvalue()
