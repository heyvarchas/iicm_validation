import math
from typing import Any

import numpy as np
from PIL import Image

from app.processing.ai_assessment.models import EvidenceRecord, MetricRecord

# Maximum analysis working resolution to bound CPU & memory safely
_MAX_FFT_SIDE = 512


def _prepare_grayscale_array(img: Image.Image) -> np.ndarray:
    """Convert image to float64 luminance array bounded to _MAX_FFT_SIDE on longest side."""
    working = img.convert("L")
    w, h = working.size
    if max(w, h) > _MAX_FFT_SIDE:
        scale = _MAX_FFT_SIDE / float(max(w, h))
        working = working.resize(
            (max(32, int(w * scale)), max(32, int(h * scale))),
            Image.Resampling.LANCZOS,
        )
    return np.asarray(working, dtype=np.float64)


def analyze_frequency_domain(
    img: Image.Image,
    *,
    file_location: str = "image",
) -> tuple[list[MetricRecord], list[EvidenceRecord], dict[str, Any]]:
    """
    Perform 2D FFT spectral and high-frequency residual analysis on an image.

    Metrics produced (all placed in correlation_group='frequency_domain_hf' so they
    cannot be double-counted as independent proofs):
    1. `spectral_radial_slope`: Log-log azimuthal power spectral density slope alpha
       (natural photographs generally follow ~1/f^alpha with alpha in ~1.6..3.2;
       extreme rolloff or spectral flattening can occur in synthetic/upsampled outputs,
       though graphic design, blur, and heavy JPEG compression also alter alpha).
    2. `periodic_spectral_peak_ratio`: Detects anomalous high-frequency periodic peaks
       in the outer 2D FFT annulus (e.g., transposed-convolution checkerboard or
       regular grid synthesis artefacts).
    3. `high_frequency_energy_ratio`: Fraction of spectral energy in the outer radial band
       compared to mid-frequencies.
    """
    arr = _prepare_grayscale_array(img)
    h, w = arr.shape
    metrics: list[MetricRecord] = []
    evidence: list[EvidenceRecord] = []

    if h < 64 or w < 64:
        return metrics, evidence, {"skipped": "resolution_too_small"}

    # Check non-trivial pixel variance (flat solid color images cannot be spectrally assessed)
    std_val = float(np.std(arr))
    if std_val < 2.0:
        return metrics, evidence, {"skipped": "near_uniform_image", "luminance_std": round(std_val, 3)}

    # Apply 2D Hann window to suppress border discontinuity leakage in FFT
    win_y = np.hanning(h)
    win_x = np.hanning(w)
    windowed = (arr - np.mean(arr)) * np.outer(win_y, win_x)

    fft2 = np.fft.fftshift(np.fft.fft2(windowed))
    power = np.abs(fft2) ** 2 + 1e-12

    cy, cx = h // 2, w // 2
    yy, xx = np.ogrid[:h, :w]
    radius = np.sqrt((yy - cy) ** 2 + (xx - cx) ** 2)
    max_r = min(cy, cx)
    r_int = radius.astype(np.int32)

    # Azimuthally averaged radial power profile
    radial_sum = np.bincount(r_int.ravel(), weights=power.ravel())
    radial_cnt = np.bincount(r_int.ravel())
    valid_r = np.arange(3, max(4, max_r - 2))
    radial_profile = radial_sum[valid_r] / np.maximum(radial_cnt[valid_r], 1)

    # 1. Log-log slope (power law exponent alpha where P(f) ~ f^(-alpha))
    log_f = np.log10(valid_r.astype(np.float64))
    log_p = np.log10(np.maximum(radial_profile, 1e-12))
    slope_coeff = float(np.polyfit(log_f, log_p, 1)[0])
    alpha = round(-slope_coeff, 3)

    # Natural photos typically fall in alpha ~ 1.6..3.3; moderate deviation -> modest indicator
    # Never pushes above 65 alone (heuristic forensic signal only).
    if 1.6 <= alpha <= 3.3:
        slope_score = 18.0
        slope_interp = "Azimuthal spectral rolloff falls within typical natural/photographic range."
    elif 1.1 <= alpha < 1.6 or 3.3 < alpha <= 4.1:
        slope_score = 38.0
        slope_interp = (
            "Mild spectral rolloff deviation; common in heavily sharpened, denoised, "
            "CGI/graphic illustrations, or diffusion-generated images."
        )
    else:
        slope_score = 54.0
        slope_interp = (
            "Notable spectral rolloff anomaly (very flat or very steep high-frequency decay); "
            "may reflect synthetic generation, heavy compression, or flat vector/CGI artwork."
        )

    metrics.append(
        MetricRecord(
            metric_name="spectral_radial_slope",
            metric_category="frequency_domain",
            correlation_group="frequency_domain_hf",
            metric_value_num=alpha,
            metric_unit="alpha",
            indicator_score=slope_score,
            weight=0.8,
            metric_interpretation=slope_interp,
            evidence_description=f"2D FFT azimuthal power-law decay exponent alpha={alpha:.3f}.",
            reliability="medium",
            limitations=(
                "Digital illustrations, 3D renders, heavy JPEG compression, and aggressive "
                "resizing also shift the 1/f^alpha spectral slope; cannot distinguish AI alone."
            ),
            detector_version="local_fft_forensics_1.0.0",
            contributes_to_score=True,
            details={"analysis_resolution": [w, h], "alpha": alpha},
        )
    )

    # 2. Periodic high-frequency spectral peak detection (checkerboard / upsampling grid)
    log_mag = np.log1p(np.abs(fft2))
    outer_mask = (radius >= max_r * 0.35) & (radius <= max_r * 0.95)
    # Mask out horizontal & vertical DC axes (natural rectangular edges create strong cross axes)
    axis_mask = (np.abs(yy - cy) <= 2) | (np.abs(xx - cx) <= 2)
    annulus_vals = log_mag[outer_mask & (~axis_mask)]

    if annulus_vals.size > 32:
        med = float(np.median(annulus_vals))
        mad = float(np.median(np.abs(annulus_vals - med))) + 1e-6
        robust_z = (annulus_vals - med) / (1.4826 * mad)
        peak_fraction = float(np.mean(robust_z > 5.0))
        max_z = float(np.max(robust_z))
    else:
        peak_fraction = 0.0
        max_z = 0.0

    # Score conservatively: periodic spikes are informative when extreme, neutral otherwise
    if max_z > 12.0 and peak_fraction > 0.004:
        peak_score = min(68.0, 42.0 + min(26.0, (max_z - 12.0) * 1.5))
        peak_interp = (
            "Pronounced off-axis periodic spikes detected in high-frequency 2D FFT spectrum "
            "(can arise from neural upsampling grids, halftoning, or repeated digital patterns)."
        )
        evidence.append(
            EvidenceRecord(
                evidence_type="frequency_periodic_peaks",
                evidence_description=(
                    f"Elevated off-axis periodic high-frequency FFT peaks detected "
                    f"(max robust Z={max_z:.2f}, spike density={peak_fraction:.4f})."
                ),
                severity="notice",
                file_location=file_location,
                technical_details={
                    "max_robust_z": round(max_z, 3),
                    "spike_fraction": round(peak_fraction, 6),
                },
            )
        )
    elif max_z > 8.0 and peak_fraction > 0.0015:
        peak_score = 35.0
        peak_interp = "Moderate off-axis high-frequency spectral peaks observed."
    else:
        peak_score = 16.0
        peak_interp = "No pronounced off-axis periodic upsampling spikes detected in 2D FFT."

    metrics.append(
        MetricRecord(
            metric_name="periodic_spectral_peak_ratio",
            metric_category="frequency_domain",
            correlation_group="frequency_domain_hf",
            metric_value_num=round(max_z, 3),
            metric_unit="robust_z",
            indicator_score=round(peak_score, 2),
            weight=1.0,
            metric_interpretation=peak_interp,
            evidence_description=(
                f"Off-axis FFT peak max robust Z={max_z:.2f}, fraction >5σ={peak_fraction:.5f}."
            ),
            reliability="medium",
            limitations=(
                "Regular man-made textures (bricks, screens, halftones, JPEG 8×8 block grids) "
                "can also produce periodic high-frequency spikes."
            ),
            detector_version="local_fft_forensics_1.0.0",
            contributes_to_score=True,
            details={
                "max_robust_z": round(max_z, 3),
                "spike_fraction": round(peak_fraction, 6),
            },
        )
    )

    # 3. High-frequency to mid-frequency energy ratio
    mid_band = radial_profile[(valid_r >= max(3, int(max_r * 0.15))) & (valid_r < int(max_r * 0.45))]
    high_band = radial_profile[(valid_r >= int(max_r * 0.55)) & (valid_r < int(max_r * 0.92))]
    if mid_band.size > 0 and high_band.size > 0:
        hf_ratio = float(np.mean(high_band) / (np.mean(mid_band) + 1e-12))
    else:
        hf_ratio = 0.0
    log_hf = round(math.log10(max(hf_ratio, 1e-12)), 3)

    if -3.5 <= log_hf <= -0.8:
        hf_score = 20.0
        hf_interp = "High-to-mid frequency energy ratio is within typical natural/edited range."
    else:
        hf_score = 44.0
        hf_interp = (
            "Unusual high-to-mid frequency energy balance (excessive smoothing or synthetic "
            "high-frequency noise floor)."
        )

    metrics.append(
        MetricRecord(
            metric_name="high_frequency_energy_ratio",
            metric_category="frequency_domain",
            correlation_group="frequency_domain_hf",
            metric_value_num=log_hf,
            metric_unit="log10_ratio",
            indicator_score=hf_score,
            weight=0.7,
            metric_interpretation=hf_interp,
            evidence_description=f"Log10 high-to-mid radial frequency energy ratio={log_hf:.3f}.",
            reliability="low",
            limitations="Highly sensitive to export sharpening, blur filters, and JPEG quality.",
            detector_version="local_fft_forensics_1.0.0",
            contributes_to_score=True,
            details={"hf_mid_ratio": round(hf_ratio, 6), "log10_ratio": log_hf},
        )
    )

    summary = {
        "analysis_resolution": [w, h],
        "spectral_radial_slope_alpha": alpha,
        "periodic_peak_max_z": round(max_z, 3),
        "periodic_peak_fraction": round(peak_fraction, 6),
        "log10_hf_mid_ratio": log_hf,
    }
    return metrics, evidence, summary
