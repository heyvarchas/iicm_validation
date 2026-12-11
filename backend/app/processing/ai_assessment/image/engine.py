from pathlib import Path
from typing import Any

from PIL import Image, ImageOps, UnidentifiedImageError

from app.core.config import Settings, get_settings
from app.models.stage5 import AssessmentStatus
from app.processing.ai_assessment.base import BaseAssessmentEngine
from app.processing.ai_assessment.confidence import evaluate_evidence_sufficiency
from app.processing.ai_assessment.image.artefacts import analyze_visual_artefacts
from app.processing.ai_assessment.image.detectors import (
    ImageAIDetector,
    build_configured_image_detectors,
)
from app.processing.ai_assessment.image.frequency import analyze_frequency_domain
from app.processing.ai_assessment.metadata.inspector import inspect_image_metadata
from app.processing.ai_assessment.models import (
    AssessmentContext,
    DetectorInfo,
    EngineDescriptor,
    EvidenceRecord,
    FileAssessmentResult,
    MetricRecord,
    NOT_ASSESSABLE_MESSAGE,
    utc_now,
)
from app.processing.ai_assessment.scoring import aggregate_metrics, summarize_scoring_groups

SUPPORTED_RASTER_FORMATS = frozenset({"jpeg", "png", "webp", "bmp", "tiff", "gif", "heif", "avif"})
_UNSUPPORTED_CODEC_FORMATS = frozenset({"heif", "avif"})


class ImageAssessmentEngine(BaseAssessmentEngine):
    """
    File-specific Image AI-Generation Assessment Engine.

    Combines:
    - Read-only EXIF, PNG text chunks, ICC profile, XMP, IPTC DigitalSourceType & C2PA scan
    - 2D FFT frequency-domain spectral analysis (power-law slope, periodic upsampling peaks, HF ratio)
    - Spatial/visual artefact analysis (noise residual tile uniformity, texture self-similarity, JPEG ELA)
    - Optional pluggable local-ML or explicitly opted-in external image AI detectors
    """

    engine_name = "image_forensics_engine"
    display_name = "Image Forensics & Provenance Engine"
    engine_version = "1.0.0"

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        detectors: list[ImageAIDetector] | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.detectors: list[ImageAIDetector] = (
            list(detectors)
            if detectors is not None
            else build_configured_image_detectors(self.settings)
        )

    def supported_formats(self) -> set[str]:
        return set(SUPPORTED_RASTER_FORMATS)

    def describe(self) -> EngineDescriptor:
        external_active = any(
            d.deployment_mode == "external_api" and d.is_configured()[0] for d in self.detectors
        )
        local_ml_active = any(
            d.deployment_mode == "local_ml" and d.is_configured()[0] for d in self.detectors
        )
        if external_active:
            cfg_status = "Local forensics active + opt-in external image detector enabled."
        elif local_ml_active:
            cfg_status = "Local forensics active + self-hosted local ML image detector enabled."
        else:
            cfg_status = (
                "Local forensic & metadata/C2PA inspection active (external ML APIs disabled by default)."
            )

        return EngineDescriptor(
            engine_name=self.engine_name,
            display_name=self.display_name,
            engine_version=self.engine_version,
            supported_file_types=sorted(SUPPORTED_RASTER_FORMATS),
            availability="available",
            configuration_status=cfg_status,
            external_service_used=external_active,
            techniques=[
                "EXIF / PNG chunk / XMP / ICC metadata inspection",
                "Read-only C2PA/JUMBF & IPTC DigitalSourceType provenance scan",
                "2D FFT azimuthal spectral slope & periodic upsampling peak detection",
                "Spatial Laplacian noise-residual tile uniformity & patch self-similarity",
                "JPEG Error Level Analysis (ELA) regional variance",
                "Pluggable local-ML / opt-in external detector integration",
            ],
            known_limitations=[
                "Local signal-processing heuristics produce uncalibrated composite indicators, not proof of AI generation.",
                "Heavy JPEG recompression, resizing, social-media stripping, digital painting, and 3D CGI renders can alter spectral and noise metrics.",
                "Missing metadata is common in legitimate exports and is never treated as evidence of AI generation.",
                "HEIF/AVIF decoding depends on installed Pillow codec plugins; unsupported files are marked not_assessable.",
                "C2PA structural scanning does not perform X.509 cryptographic trust-chain verification locally.",
            ],
        )

    def assess_image_path(
        self,
        *,
        file_path: Path,
        file_id: str,
        filename: str,
        relative_path: str,
        detected_format: str,
        file_location: str = "image",
        max_file_size_bytes: int | None = None,
    ) -> FileAssessmentResult:
        """Reusable helper allowing Video, Design, Document, and 3D engines to assess extracted images."""
        ctx = AssessmentContext(
            submission_id="embedded",
            file_id=file_id,
            file_path=file_path,
            filename=filename,
            relative_path=relative_path,
            detected_format=detected_format,
            file_category="image",
            original_extension=file_path.suffix.lower(),
            size_bytes=file_path.stat().st_size if file_path.is_file() else 0,
            temp_dir=file_path.parent,
            max_file_size_bytes=max_file_size_bytes or self.settings.ai_assessment_max_file_size_bytes,
        )
        return self._assess_internal(ctx, file_location=file_location)

    def assess(self, context: AssessmentContext) -> FileAssessmentResult:
        return self._assess_internal(context, file_location=context.relative_path)

    def _assess_internal(
        self,
        context: AssessmentContext,
        *,
        file_location: str,
    ) -> FileAssessmentResult:
        started = utc_now()
        fmt = (context.detected_format or "").lower()

        # Respect configured file-size safety cap
        if context.size_bytes > context.max_file_size_bytes:
            return FileAssessmentResult(
                file_id=context.file_id,
                filename=context.filename,
                relative_path=context.relative_path,
                file_type=fmt or "image",
                file_category="image",
                engine_used=self.engine_name,
                engine_version=self.engine_version,
                assessment_status=AssessmentStatus.NOT_ASSESSABLE,
                evidence_sufficiency=AssessmentStatus.NOT_ASSESSABLE,
                sufficiency_reason=(
                    f"Image exceeds configured assessment size limit "
                    f"({context.max_file_size_bytes // (1024 * 1024)} MB)."
                ),
                summary_message=NOT_ASSESSABLE_MESSAGE,
                limitations=["File size exceeded safety cap to protect worker memory."],
                started_at=started,
                completed_at=utc_now(),
            )

        if context.is_corrupted or not context.file_path.is_file():
            return FileAssessmentResult(
                file_id=context.file_id,
                filename=context.filename,
                relative_path=context.relative_path,
                file_type=fmt or "image",
                file_category="image",
                engine_used=self.engine_name,
                engine_version=self.engine_version,
                assessment_status=AssessmentStatus.ASSESSMENT_FAILED,
                evidence_sufficiency=AssessmentStatus.ASSESSMENT_FAILED,
                sufficiency_reason="Image file is corrupted or unreadable; cannot be assessed.",
                summary_message="Assessment failed because the image could not be safely decoded.",
                error_message=context.corrupted_reason or "Image file missing or corrupted.",
                limitations=["A failed assessment is NOT a negative AI-generation result."],
                started_at=started,
                completed_at=utc_now(),
            )

        # Safe decode with Pillow decompression bomb guard
        prev_max_pixels = Image.MAX_IMAGE_PIXELS
        Image.MAX_IMAGE_PIXELS = 80_000_000  # ~80 MP safety cap against decompression bombs
        try:
            with Image.open(context.file_path) as probe:
                probe.verify()
            pil_img = Image.open(context.file_path)
            pil_img.load()
            # Handle animated GIFs by taking first frame cleanly
            if getattr(pil_img, "is_animated", False):
                pil_img.seek(0)
                pil_img.load()
            transposed = ImageOps.exif_transpose(pil_img)
            if transposed is not pil_img:
                pil_img.close()
                pil_img = transposed
        except Image.DecompressionBombError as exc:
            return FileAssessmentResult(
                file_id=context.file_id,
                filename=context.filename,
                relative_path=context.relative_path,
                file_type=fmt or "image",
                file_category="image",
                engine_used=self.engine_name,
                engine_version=self.engine_version,
                assessment_status=AssessmentStatus.ASSESSMENT_FAILED,
                evidence_sufficiency=AssessmentStatus.ASSESSMENT_FAILED,
                sufficiency_reason="Image rejected by decompression-bomb pixel limit guard.",
                summary_message="Assessment halted for safety: image exceeds pixel decompression limit.",
                error_message=f"DecompressionBombError: {exc}",
                limitations=["Safety guard prevented decoding an excessively large image."],
                started_at=started,
                completed_at=utc_now(),
            )
        except (UnidentifiedImageError, OSError, ValueError, SyntaxError) as exc:
            if fmt in _UNSUPPORTED_CODEC_FORMATS:
                return FileAssessmentResult(
                    file_id=context.file_id,
                    filename=context.filename,
                    relative_path=context.relative_path,
                    file_type=fmt,
                    file_category="image",
                    engine_used=self.engine_name,
                    engine_version=self.engine_version,
                    assessment_status=AssessmentStatus.NOT_ASSESSABLE,
                    evidence_sufficiency=AssessmentStatus.NOT_ASSESSABLE,
                    sufficiency_reason=(
                        f"Codec for {fmt.upper()} is not installed in the current runtime "
                        "(requires optional pillow-heif/avif plugin)."
                    ),
                    summary_message=NOT_ASSESSABLE_MESSAGE,
                    limitations=[
                        f"{fmt.upper()} decoding is unavailable without optional HEIF/AVIF codec libraries."
                    ],
                    started_at=started,
                    completed_at=utc_now(),
                )
            return FileAssessmentResult(
                file_id=context.file_id,
                filename=context.filename,
                relative_path=context.relative_path,
                file_type=fmt or "image",
                file_category="image",
                engine_used=self.engine_name,
                engine_version=self.engine_version,
                assessment_status=AssessmentStatus.ASSESSMENT_FAILED,
                evidence_sufficiency=AssessmentStatus.ASSESSMENT_FAILED,
                sufficiency_reason="Image decoding failed due to corrupted or malformed bytes.",
                summary_message="Assessment failed: unable to decode image.",
                error_message=f"{exc.__class__.__name__}: {exc}",
                limitations=["A failed assessment is NOT a negative AI-generation result."],
                started_at=started,
                completed_at=utc_now(),
            )
        finally:
            Image.MAX_IMAGE_PIXELS = prev_max_pixels

        try:
            actual_fmt = (pil_img.format or fmt or "image").lower()
            if actual_fmt == "jpg":
                actual_fmt = "jpeg"

            metrics: list[MetricRecord] = []
            evidence: list[EvidenceRecord] = []
            techniques: list[str] = [
                "Metadata & Provenance Inspection (EXIF/XMP/PNG Chunks/ICC/C2PA)",
                "2D FFT Frequency-Domain Spectral Analysis",
                "Spatial & Visual Artefact Analysis",
            ]
            limitations: list[str] = [
                "Composite indicator scores are NOT statistically calibrated probabilities and do not prove AI generation.",
                "Missing metadata is normal after standard exports and never increases the AI indicator score.",
                "Digital painting, heavy Photoshop retouching, 3D renders, and recompression can influence forensic metrics.",
            ]
            detector_infos: list[DetectorInfo] = [
                DetectorInfo(
                    detector_name="local_image_forensics_suite",
                    model_version=self.engine_version,
                    architecture="Deterministic signal-processing forensics (2D FFT + spatial residual + ELA + metadata/C2PA)",
                    intended_use="Local privacy-preserving forensic screening for human evaluator triage",
                    supported_formats=sorted(SUPPORTED_RASTER_FORMATS),
                    deployment_mode="local_forensic",
                    is_calibrated_probability=False,
                    configured=True,
                    interpretation="Local forensic signal suite executed on decoded pixels and raw headers.",
                    known_limitations=[
                        "Not a learned classifier; heuristic composite indicators cannot prove synthetic origin.",
                    ],
                )
            ]

            # 1. Metadata & C2PA/IPTC Provenance Inspection
            meta_res = inspect_image_metadata(context.file_path, pil_img)
            if meta_res.has_direct_ai_provenance:
                prov_score = 88.0 if (
                    meta_res.provenance.has_direct_ai_provenance and meta_res.ai_metadata_indicators
                ) else 82.0
                metrics.append(
                    MetricRecord(
                        metric_name="generative_ai_provenance_metadata",
                        metric_category="metadata_provenance",
                        correlation_group="ai_provenance_metadata",
                        metric_value_text="; ".join(meta_res.ai_metadata_indicators[:4]),
                        indicator_score=prov_score,
                        weight=2.2,
                        metric_interpretation=(
                            "Explicit generative-AI provenance or generation-parameter metadata "
                            "detected in file headers/chunks. Strong indicator requiring human verification."
                        ),
                        evidence_description="; ".join(meta_res.ai_metadata_indicators[:4]),
                        reliability="high",
                        limitations=(
                            "Metadata and unverified C2PA markers can be edited, forged, or carried "
                            "over from reference assets; human review is still required."
                        ),
                        detector_version="local_provenance_scanner_1.0.0",
                        contributes_to_score=True,
                        details={
                            "ai_metadata_indicators": meta_res.ai_metadata_indicators,
                            "provenance": meta_res.provenance.raw_summary,
                        },
                    )
                )
                for hit in meta_res.ai_metadata_indicators:
                    evidence.append(
                        EvidenceRecord(
                            evidence_type="ai_provenance_metadata",
                            evidence_description=hit,
                            severity="high_indicator",
                            file_location=file_location,
                            supporting_metadata={
                                "software_tags": meta_res.software_tags,
                                "c2pa_manifest_present": meta_res.provenance.c2pa_manifest_present,
                                "c2pa_signature_verified": meta_res.provenance.c2pa_signature_verified,
                            },
                        )
                    )
            else:
                # Observational metadata summary — NEVER contributes to score!
                meta_summary_text = (
                    f"EXIF={'present' if meta_res.has_exif else 'absent'}, "
                    f"XMP={'present' if meta_res.has_xmp else 'absent'}, "
                    f"ICC={'present' if meta_res.has_icc_profile else 'absent'}, "
                    f"C2PA={'present' if meta_res.provenance.c2pa_manifest_present else 'absent'}"
                )
                metrics.append(
                    MetricRecord(
                        metric_name="metadata_provenance_summary",
                        metric_category="metadata_provenance",
                        correlation_group="observational_metadata",
                        metric_value_text=meta_summary_text,
                        indicator_score=None,
                        weight=0.0,
                        metric_interpretation=(
                            "No explicit generative-AI metadata or provenance assertions found. "
                            "Missing metadata is NOT evidence of AI generation, and standard editor "
                            "tags do not prove human authorship."
                        ),
                        evidence_description=meta_summary_text,
                        reliability="observational",
                        limitations="Metadata can be stripped or modified during normal export workflows.",
                        detector_version="local_provenance_scanner_1.0.0",
                        contributes_to_score=False,
                        details={
                            "exif": meta_res.exif_summary,
                            "software_tags": meta_res.software_tags,
                            "timestamps": meta_res.timestamps,
                            "has_icc_profile": meta_res.has_icc_profile,
                            "conventional_editors": meta_res.conventional_editor_tags,
                        },
                    )
                )

            # 2. Frequency-domain analysis
            freq_metrics, freq_evidence, freq_summary = analyze_frequency_domain(
                pil_img, file_location=file_location
            )
            metrics.extend(freq_metrics)
            evidence.extend(freq_evidence)

            # 3. Visual & spatial artefact analysis
            art_metrics, art_evidence, art_summary = analyze_visual_artefacts(
                pil_img, original_format=actual_fmt, file_location=file_location
            )
            metrics.extend(art_metrics)
            evidence.extend(art_evidence)

            # 4. Optional ML / External detectors (collapsed into ONE correlation_group='ml_image_detectors')
            has_calibrated_det = False
            has_uncalibrated_det = False
            for detector in self.detectors:
                configured, _ = detector.is_configured()
                if not configured:
                    detector_infos.append(detector.descriptor())
                    continue
                techniques.append(f"ML Detector ({detector.detector_name} v{detector.model_version})")
                outcome = detector.predict(context.file_path)
                detector_infos.append(outcome.detector_info)
                if outcome.success and outcome.score_0_100 is not None:
                    if outcome.detector_info.is_calibrated_probability:
                        has_calibrated_det = True
                    else:
                        has_uncalibrated_det = True
                    metrics.append(
                        MetricRecord(
                            metric_name=f"detector_{detector.detector_name}",
                            metric_category="ml_detector",
                            correlation_group="ml_image_detectors",
                            metric_value_num=outcome.score_0_100,
                            metric_unit="%",
                            indicator_score=outcome.score_0_100,
                            weight=2.0,
                            metric_interpretation=outcome.detector_info.interpretation,
                            evidence_description=(
                                f"Detector '{detector.detector_name}' ({detector.model_version}) "
                                f"output: {outcome.score_0_100:.1f}%."
                            ),
                            reliability="high",
                            limitations="; ".join(outcome.detector_info.known_limitations),
                            detector_version=f"{detector.detector_name}:{outcome.detector_info.model_version}",
                            contributes_to_score=True,
                            details=outcome.raw_payload,
                        )
                    )
                    if outcome.score_0_100 > self.settings.ai_assessment_red_flag_threshold:
                        evidence.append(
                            EvidenceRecord(
                                evidence_type="ml_detector_high_indicator",
                                evidence_description=(
                                    f"Configured detector '{detector.detector_name}' returned "
                                    f"an elevated indicator score of {outcome.score_0_100:.1f}%."
                                ),
                                severity="high_indicator",
                                file_location=file_location,
                                technical_details=outcome.detector_info.to_dict(),
                            )
                        )
                elif outcome.error_message:
                    limitations.append(
                        f"Configured detector '{detector.detector_name}' failed: {outcome.error_message}"
                    )

            # 5. Correlation-aware aggregation & strict sufficiency evaluation
            agg = aggregate_metrics(
                metrics,
                red_flag_threshold=self.settings.ai_assessment_red_flag_threshold,
                has_direct_ai_provenance=meta_res.has_direct_ai_provenance,
                has_calibrated_detector=has_calibrated_det,
                has_uncalibrated_detector=has_uncalibrated_det,
            )

            domain_note = ""
            if freq_summary.get("skipped") or art_summary.get("skipped"):
                skip_reason = freq_summary.get("skipped") or art_summary.get("skipped")
                domain_note = (
                    f"Image visual/spectral analysis was skipped ({skip_reason}; image may be too "
                    "small or nearly uniform in color)."
                )
                limitations.append(domain_note)

            sufficiency = evaluate_evidence_sufficiency(
                metrics=metrics,
                aggregation=agg,
                min_independent_groups=2,
                allow_single_high_reliability=True,
                domain_note=domain_note,
            )

            limitations.extend(meta_res.notes)

            if not sufficiency.allow_score:
                return FileAssessmentResult(
                    file_id=context.file_id,
                    filename=context.filename,
                    relative_path=context.relative_path,
                    file_type=actual_fmt,
                    file_category="image",
                    engine_used=self.engine_name,
                    engine_version=self.engine_version,
                    assessment_status=AssessmentStatus.INSUFFICIENT_EVIDENCE,
                    evidence_sufficiency=AssessmentStatus.INSUFFICIENT_EVIDENCE,
                    sufficiency_reason=sufficiency.reason,
                    overall_score=None,
                    score_type=None,
                    is_calibrated_probability=False,
                    classification=None,
                    red_flag=False,
                    red_flag_warning=None,
                    techniques_used=techniques,
                    metrics=metrics,
                    evidence=evidence,
                    detectors=detector_infos,
                    limitations=limitations,
                    summary_message=(
                        f"Insufficient evidence to assign an AI-generation indicator score: {sufficiency.reason}"
                    ),
                    metadata={
                        "dimensions": [pil_img.width, pil_img.height],
                        "color_mode": pil_img.mode,
                        "frequency_summary": freq_summary,
                        "artefact_summary": art_summary,
                        "scoring_groups": summarize_scoring_groups(agg),
                    },
                    started_at=started,
                    completed_at=utc_now(),
                )

            summary_msg = (
                f"Composite indicator score {agg.overall_score:.1f}% ({agg.classification.value if agg.classification else 'unclassified'}) "
                f"across {agg.independent_groups_count} independent evidence group(s)."
            )
            if agg.red_flag and agg.red_flag_warning:
                summary_msg = f"{agg.red_flag_warning} ({summary_msg})"

            return FileAssessmentResult(
                file_id=context.file_id,
                filename=context.filename,
                relative_path=context.relative_path,
                file_type=actual_fmt,
                file_category="image",
                engine_used=self.engine_name,
                engine_version=self.engine_version,
                assessment_status=AssessmentStatus.ASSESSED,
                evidence_sufficiency=AssessmentStatus.ASSESSED,
                sufficiency_reason=sufficiency.reason,
                overall_score=agg.overall_score,
                score_type=agg.score_type,
                is_calibrated_probability=agg.is_calibrated_probability,
                classification=agg.classification,
                red_flag=agg.red_flag,
                red_flag_warning=agg.red_flag_warning,
                techniques_used=techniques,
                metrics=metrics,
                evidence=evidence,
                detectors=detector_infos,
                limitations=limitations,
                summary_message=summary_msg,
                metadata={
                    "dimensions": [pil_img.width, pil_img.height],
                    "color_mode": pil_img.mode,
                    "frequency_summary": freq_summary,
                    "artefact_summary": art_summary,
                    "scoring_groups": summarize_scoring_groups(agg),
                    "scoring_notes": agg.scoring_notes,
                },
                started_at=started,
                completed_at=utc_now(),
            )
        finally:
            pil_img.close()
