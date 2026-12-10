from dataclasses import dataclass, field
from typing import Any


@dataclass
class ExtractedImageCandidate:
    """In-memory representation of a discovered image (or non-assessable asset notice)."""

    temp_key: str
    parent_file_id: str
    parent_original_path: str
    parent_final_path: str | None
    image_location: str
    extraction_method: str
    is_standalone: bool

    assessable: bool = True
    not_assessable_reason: str | None = None
    filtered_out: bool = False
    filter_reason: str | None = None

    width: int | None = None
    height: int | None = None
    image_format: str | None = None
    mime_type: str | None = None
    size_bytes: int | None = None
    sha256: str | None = None
    perceptual_hash: str | None = None

    is_exact_duplicate: bool = False
    duplicate_of_temp_key: str | None = None
    near_duplicate_of_temp_key: str | None = None
    near_duplicate_hamming_distance: int | None = None

    extracted_storage_path: str | None = None
    thumbnail_storage_path: str | None = None
    raw_bytes: bytes | None = None
    thumbnail_bytes: bytes | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
