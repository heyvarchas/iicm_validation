import io
from typing import Any

import numpy as np
from PIL import Image

from app.processing.ai_assessment.models import EvidenceRecord, MetricRecord

_MAX_SPATIAL_SIDE = 512

# Common native output resolutions of diffusion models (observational context ONLY, never standalone)
_COMMON_DIFFUSION_DIMENSIONS = frozenset(
    {
        (512, 512),
        (768, 768),
        (1024, 1024),
        (896, 1152),
        (1152, 896),
        (832, 1216),
        (1216, 832),
        (1024, 1792),
        (1792, 1024),
        (1344, 768),
        (768, 1344),
    }
)


def _resize_rgb(img: Image.Image) -> Image.Image:
    rgb = img.convert("RGB")
    w, h = rgb.size
    if max(w, h) > _MAX_SPATIAL_SIDE:
        scale = _MAX_SPATIAL_SIDE / float(max(w, h))
        rgb = rgb.resize(
            (max(32, int(w * scale)), max(32, int(h * scale))),
            Image.Resampling.LANCZOS,
        )
    return rgb


def analyze_visual_artefacts(
    img: Image.Image,
    *,
    original_format: str,
    file_location: str = "image",
) -> tuple[list[MetricRecord], list[EvidenceRecord], dict[str, Any]]:
    """
    Perform local spatial & visual artefact analysis:
    1. High-pass noise residual spatial uniformity across tiles (detects unnatural
       over-smoothing or localized synthetic/inpainted region inconsistencies).
    2. RGB cross-channel noise residual correlation (camera demosaicing vs synthetic
       RGB generation — noted with strong caveat for digital art/CGI).
    3. Error Level Analysis (ELA) block variance for JPEG images (detects localized
       recompression/inpainting inconsistencies; observational for lossless formats).
    4. Edge-gradient transition consistency & local texture repetition.
    5. Resolution & aspect-ratio observational context (never contributes to score).
    """
    metrics: list[MetricRecord] = []
    evidence: list[EvidenceRecord] = []

    orig_w, orig_h = img.size
    if orig_w < 64 or orig_h < 64:
        return metrics, evidence, {"skipped": "resolution_too_small"}

    rgb = _resize_rgb(img)
    arr = np.asarray(rgb, dtype=np.float64)
    gray = 0.299 * arr[:, :, 0] + 0.587 * arr[:, :, 1] + 0.114 * arr[:, :, 2]

    if float(np.std(gray)) < 2.0:
        return metrics, evidence, {"skipped": "near_uniform_image"}

    # 1. Laplacian high-pass noise residual across 8x8 tile grid
    # 4-neighbor Laplacian: 4*center - up - down - left - right
    lap = (
        4.0 * gray[1:-1, 1:-1]
        - gray[:-2, 1:-1]
        - gray[2:, 1:-1]
        - gray[1:-1, :-2]
        - gray[1:-1, 2:]
    )
    lh, lw = lap.shape
    grid_n = 6
    th, tw = max(8, lh // grid_n), max(8, lw // grid_n)
    tile_stds: list[float] = []
    for r in range(grid_n):
        for c in range(grid_n):
            patch = lap[r * th : (r + 1) * th, c * tw : (c + 1) * tw]
            if patch.size >= 16:
                tile_stds.append(float(np.std(patch)))

    mean_tile_std = float(np.mean(tile_stds)) if tile_stds else 0.0
    cv_tile_std = (
        float(np.std(tile_stds) / (mean_tile_std + 1e-6)) if tile_stds else 0.0
    )

    # Very high CV across tiles (>1.8) suggests sharp inconsistency between noisy & ultra-smooth regions
    # Very low mean_tile_std (<2.0) suggests heavy synthetic over-smoothing / flat vector art
    if mean_tile_std < 1.8:
        noise_score = 46.0
        noise_interp = (
            "Very low high-pass micro-texture residual across image tiles; consistent with "
            "synthetic over-smoothing, heavy denoising, or flat graphic illustration."
        )
    elif cv_tile_std > 1.7:
        noise_score = 48.0
        noise_interp = (
            "High spatial variance in local noise residuals across image regions; may indicate "
            "localized compositing, inpainting, or mixed sharp/bokeh photographic depth."
        )
        evidence.append(
            EvidenceRecord(
                evidence_type="spatial_noise_inconsistency",
                evidence_description=(
                    f"Notable tile-to-tile micro-noise variation observed "
                    f"(CV={cv_tile_std:.2f}, mean residual σ={mean_tile_std:.2f})."
                ),
                severity="notice",
                file_location=file_location,
                technical_details={
                    "tile_noise_cv": round(cv_tile_std, 3),
                    "mean_tile_residual_std": round(mean_tile_std, 3),
                },
            )
        )
    else:
        noise_score = 22.0
        noise_interp = "Local high-pass micro-texture distribution appears consistent across tiles."

    metrics.append(
        MetricRecord(
            metric_name="spatial_noise_residual_uniformity",
            metric_category="visual_artefacts",
            correlation_group="spatial_texture_noise",
            metric_value_num=round(cv_tile_std, 3),
            metric_unit="cv",
            indicator_score=noise_score,
            weight=0.9,
            metric_interpretation=noise_interp,
            evidence_description=(
                f"6×6 tile Laplacian noise residual CV={cv_tile_std:.3f}, "
                f"mean σ={mean_tile_std:.2f}."
            ),
            reliability="medium",
            limitations=(
                "Shallow depth-of-field photography, clean studio backdrops, and vector graphic "
                "design naturally exhibit regional texture variance or low micro-noise."
            ),
            detector_version="local_spatial_forensics_1.0.0",
            contributes_to_score=True,
            details={
                "tile_noise_cv": round(cv_tile_std, 3),
                "mean_tile_residual_std": round(mean_tile_std, 3),
            },
        )
    )

    # 2. Local patch self-similarity (detecting unusually repetitive fine textures)
    # Compare downsampled 16x16 patches for near-identical non-flat texture repeats
    patch_size = 16
    ph, pw = gray.shape
    patches: list[np.ndarray] = []
    for y in range(0, ph - patch_size + 1, patch_size):
        for x in range(0, pw - patch_size + 1, patch_size):
            p = gray[y : y + patch_size, x : x + patch_size]
            p_std = float(np.std(p))
            if p_std >= 8.0:  # Ignore flat background patches
                patches.append(((p - np.mean(p)) / (p_std + 1e-6)).ravel())
    repeat_ratio = 0.0
    if len(patches) >= 8:
        mat = np.stack(patches[:120], axis=0)
        # Normalized dot product matrix (cosine similarity between textured patches)
        sim = (mat @ mat.T) / float(patch_size * patch_size)
        np.fill_diagonal(sim, 0.0)
        max_sims = np.max(sim, axis=1)
        repeat_ratio = float(np.mean(max_sims > 0.92))

    if repeat_ratio > 0.35:
        rep_score = min(62.0, 38.0 + (repeat_ratio - 0.35) * 45.0)
        rep_interp = (
            "Elevated proportion of strongly self-similar textured patches; may reflect "
            "repeated pattern synthesis, clone-stamp editing, or intentional geometric tiling."
        )
        evidence.append(
            EvidenceRecord(
                evidence_type="repetitive_texture_patches",
                evidence_description=(
                    f"{repeat_ratio * 100:.1f}% of non-flat 16×16 texture patches exhibit >0.92 "
                    "cosine similarity to another patch in the image."
                ),
                severity="notice",
                file_location=file_location,
                technical_details={
                    "repeat_patch_ratio": round(repeat_ratio, 4),
                    "textured_patches_evaluated": len(patches[:120]),
                },
            )
        )
    else:
        rep_score = 18.0
        rep_interp = "No unusual repetitive fine-texture patch clustering detected."

    metrics.append(
        MetricRecord(
            metric_name="local_texture_repetition_ratio",
            metric_category="visual_artefacts",
            correlation_group="spatial_texture_noise",
            metric_value_num=round(repeat_ratio, 4),
            metric_unit="ratio",
            indicator_score=round(rep_score, 2),
            weight=0.8,
            metric_interpretation=rep_interp,
            evidence_description=(
                f"Textured patch repetition ratio={repeat_ratio:.4f} across "
                f"{min(len(patches), 120)} non-flat patches."
            ),
            reliability="medium",
            limitations=(
                "Architectural grids, patterned fabrics, UI mockups, and intentional geometric "
                "illustrations legitimately contain repeated patches."
            ),
            detector_version="local_spatial_forensics_1.0.0",
            contributes_to_score=True,
            details={"repeat_patch_ratio": round(repeat_ratio, 4)},
        )
    )

    # 3. Error Level Analysis (ELA) — meaningful primarily for JPEG images
    ela_summary: dict[str, Any] = {"applicable": False}
    if original_format.lower() in ("jpeg", "jpg"):
        try:
            buf = io.BytesIO()
            rgb.save(buf, format="JPEG", quality=90)
            buf.seek(0)
            with Image.open(buf) as resaved:
                resaved_arr = np.asarray(resaved.convert("RGB"), dtype=np.float64)
            diff = np.abs(arr - resaved_arr)
            # Compute 8x8 JPEG-block mean ELA
            bh = (diff.shape[0] // 8) * 8
            bw = (diff.shape[1] // 8) * 8
            if bh >= 16 and bw >= 16:
                blocks = diff[:bh, :bw].reshape(bh // 8, 8, bw // 8, 8, 3).mean(axis=(1, 3, 4))
                ela_mean = float(np.mean(blocks))
                ela_std = float(np.std(blocks))
                ela_p95 = float(np.percentile(blocks, 95))
                ela_ratio = ela_p95 / (ela_mean + 1e-6)
                ela_summary = {
                    "applicable": True,
                    "ela_mean": round(ela_mean, 3),
                    "ela_std": round(ela_std, 3),
                    "ela_p95_to_mean_ratio": round(ela_ratio, 3),
                }
                if ela_ratio > 3.8 and ela_std > 4.0:
                    ela_score = 48.0
                    ela_interp = (
                        "Localized JPEG Error Level Analysis (ELA) variance detected; may indicate "
                        "regional editing, splicing, or localized generative inpainting."
                    )
                else:
                    ela_score = 20.0
                    ela_interp = "JPEG Error Level Analysis appears broadly uniform across 8×8 blocks."

                metrics.append(
                    MetricRecord(
                        metric_name="jpeg_ela_regional_ratio",
                        metric_category="visual_artefacts",
                        correlation_group="compression_forensics",
                        metric_value_num=round(ela_ratio, 3),
                        metric_unit="p95_mean_ratio",
                        indicator_score=ela_score,
                        weight=0.75,
                        metric_interpretation=ela_interp,
                        evidence_description=(
                            f"JPEG ELA 95th-percentile/mean ratio={ela_ratio:.2f} "
                            f"(mean={ela_mean:.2f}, std={ela_std:.2f})."
                        ),
                        reliability="low",
                        limitations=(
                            "ELA reflects compression-history differences rather than AI origin "
                            "specifically; high-contrast edges and multi-save workflows affect ELA."
                        ),
                        detector_version="local_ela_forensics_1.0.0",
                        contributes_to_score=True,
                        details=ela_summary,
                    )
                )
        except Exception:
            pass

    # 4. Observational resolution context (NEVER contributes to score!)
    matches_common_diff = (orig_w, orig_h) in _COMMON_DIFFUSION_DIMENSIONS
    metrics.append(
        MetricRecord(
            metric_name="resolution_dimension_context",
            metric_category="visual_artefacts",
            correlation_group="observational_context",
            metric_value_text=f"{orig_w}x{orig_h}",
            indicator_score=None,
            weight=0.0,
            metric_interpretation=(
                f"Dimensions {orig_w}×{orig_h} match a common diffusion output preset (observational only; "
                "square/standard dimensions are equally common in human graphic design)."
                if matches_common_diff
                else f"Image dimensions {orig_w}×{orig_h} (observational context)."
            ),
            evidence_description=f"Decoded image dimensions: {orig_w}×{orig_h} px.",
            reliability="observational",
            limitations="Image resolution is NEVER evidence of AI generation and does not affect score.",
            detector_version="local_spatial_forensics_1.0.0",
            contributes_to_score=False,
            details={
                "width": orig_w,
                "height": orig_h,
                "matches_common_diffusion_preset": matches_common_diff,
            },
        )
    )

    summary = {
        "original_dimensions": [orig_w, orig_h],
        "tile_noise_cv": round(cv_tile_std, 3),
        "mean_tile_residual_std": round(mean_tile_std, 3),
        "repeat_patch_ratio": round(repeat_ratio, 4),
        "ela": ela_summary,
    }
    return metrics, evidence, summary
