from app.processing.image_extraction.hashing import hamming_distance
from app.processing.image_extraction.models import ExtractedImageCandidate


def deduplicate_images(
    candidates: list[ExtractedImageCandidate],
    *,
    near_duplicate_hamming_threshold: int = 6,
) -> dict[str, int]:
    """
    Identify exact duplicates (via cryptographic SHA-256) and near-duplicates
    (via 64-bit perceptual dHash Hamming distance).

    Important guarantees:
    - Every extracted image record is preserved with parent-file traceability.
    - Exact duplicates are marked `is_exact_duplicate=True` pointing to the first
      seen image's `temp_key` so reverse-image search can reuse results without
      duplicate API requests.
    - Near-duplicates are annotated with `near_duplicate_of_temp_key` and distance,
      and are NEVER discarded (they remain independently searchable).
    """
    first_by_sha256: dict[str, str] = {}
    unique_phash_anchors: list[tuple[str, str]] = []  # (temp_key, perceptual_hash)

    unique_count = 0
    exact_dup_count = 0
    near_dup_count = 0

    for item in candidates:
        if not item.assessable or item.filtered_out or not item.sha256:
            continue

        existing_exact = first_by_sha256.get(item.sha256)
        if existing_exact is not None:
            item.is_exact_duplicate = True
            item.duplicate_of_temp_key = existing_exact
            exact_dup_count += 1
            continue

        first_by_sha256[item.sha256] = item.temp_key
        unique_count += 1

        if item.perceptual_hash:
            best_anchor: str | None = None
            best_dist: int | None = None
            for anchor_key, anchor_phash in unique_phash_anchors:
                try:
                    dist = hamming_distance(item.perceptual_hash, anchor_phash)
                except ValueError:
                    continue
                if dist <= near_duplicate_hamming_threshold:
                    if best_dist is None or dist < best_dist:
                        best_dist = dist
                        best_anchor = anchor_key

            if best_anchor is not None and best_dist is not None:
                item.near_duplicate_of_temp_key = best_anchor
                item.near_duplicate_hamming_distance = best_dist
                near_dup_count += 1

            unique_phash_anchors.append((item.temp_key, item.perceptual_hash))

    return {
        "unique_images_count": unique_count,
        "duplicate_images_count": exact_dup_count,
        "near_duplicate_images_count": near_dup_count,
    }
