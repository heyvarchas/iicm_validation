from pathlib import Path
import shutil
import tempfile
from typing import Any
import xml.etree.ElementTree as ET
import zipfile

from app.core.config import Settings, get_settings
from app.models.stage5 import AssessmentStatus
from app.processing.ai_assessment.base import BaseAssessmentEngine
from app.processing.ai_assessment.confidence import evaluate_evidence_sufficiency
from app.processing.ai_assessment.design.psd_parser import inspect_psd_structure
from app.processing.ai_assessment.image.engine import ImageAssessmentEngine
from app.processing.ai_assessment.metadata.inspector import extract_xmp_info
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
from app.processing.ai_assessment.provenance.c2pa import inspect_c2pa_and_iptc_bytes
from app.processing.ai_assessment.scoring import aggregate_metrics, summarize_scoring_groups
from app.processing.image_extraction.project_files import (
    extract_ai_images,
    extract_kra_images,
    extract_psd_images,
)

SUPPORTED_DESIGN_FORMATS = frozenset({"psd", "psb", "kra", "ai", "xcf"})
UNSUPPORTED_DESIGN_FORMATS = frozenset({"fig", "xd", "indd", "eps"})


class DesignProjectAssessmentEngine(BaseAssessmentEngine):
    """
    File-specific Design & Layered-Project AI-Generation Assessment Engine.

    Supports:
    - PSD (`.psd`): Read-only binary layer/mask/adjustment/smart-object/blend-mode/metadata
      inspection + Pillow composite/layer raster extraction delegated to ImageAssessmentEngine.
    - PSB (`.psb` / `8BPS` v2): Explicitly detected and reported as `not_assessable` with exact limitation.
    - KRA (`.kra`): Read-only Krita ZIP `maindoc.xml` layer hierarchy + `mergedimage.png` forensics.
    - AI (`.ai`): PDF-compatible stream raster extraction + XMP/C2PA metadata scan; non-PDF `.ai`
      marked `not_assessable`.
    - XCF (`.xcf`): Read-only GIMP header inspection (version, dimensions); full XCF tile decoding
      unavailable -> returns `not_assessable` for visual assessment with explicit explanation.

    Policy guarantees:
    - Never assumes a flattened design is AI-generated.
    - Never assumes a highly layered design is human-generated.
    """

    engine_name = "design_layered_engine"
    display_name = "Design & Layered-Project Forensics Engine"
    engine_version = "1.0.0"

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        image_engine: ImageAssessmentEngine | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.image_engine = image_engine or ImageAssessmentEngine(settings=self.settings)

    def supported_formats(self) -> set[str]:
        return set(SUPPORTED_DESIGN_FORMATS)

    def describe(self) -> EngineDescriptor:
        return EngineDescriptor(
            engine_name=self.engine_name,
            display_name=self.display_name,
            engine_version=self.engine_version,
            supported_file_types=sorted(SUPPORTED_DESIGN_FORMATS),
            availability="available",
            configuration_status=(
                "Read-only PSD/KRA/PDF-compatible AI structure & embedded visual forensics active; "
                "PSB, XCF raster tiles, and proprietary formats (FIG/XD/INDD/EPS) reported as not_assessable."
            ),
            external_service_used=self.image_engine.describe().external_service_used,
            techniques=[
                "Read-only PSD 8BPS/8BIM binary header, layer hierarchy, masks, adjustment & smart-object inspection",
                "Krita (.kra) XML layer-tree & merged raster preview inspection",
                "PDF-compatible Illustrator (.ai) embedded raster & XMP/C2PA inspection",
                "Extracted composite/layer image forensics via Image Assessment Engine",
            ],
            known_limitations=[
                "A flattened design is NOT evidence of AI generation, and a multi-layer design is NOT proof of human authorship.",
                "PSB (Photoshop Large Document Format v2) layer/raster decoding is not supported by the installed read-only adapter.",
                "GIMP XCF compressed tile decoding and non-PDF proprietary formats (FIG, XD, INDD, EPS) are not assessable.",
                "Composite indicator scores reflect extracted visual/metadata evidence and are not calibrated probabilities.",
            ],
        )

    def _assess_extracted_candidates(
        self,
        candidates: list[Any],
        context: AssessmentContext,
    ) -> tuple[list[MetricRecord], list[EvidenceRecord], list[dict[str, Any]], bool]:
        """Run extracted composite/layer PNG bytes through ImageAssessmentEngine."""
        assessable_cands = [c for c in candidates if getattr(c, "assessable", False) and getattr(c, "raw_bytes", None)]
        if not assessable_cands:
            return [], [], [], False

        context.temp_dir.mkdir(parents=True, exist_ok=True)
        work_dir = Path(tempfile.mkdtemp(prefix="stage5_design_", dir=str(context.temp_dir)))
        layer_results: list[dict[str, Any]] = []
        metrics: list[MetricRecord] = []
        evidence: list[EvidenceRecord] = []
        scores: list[float] = []
        any_direct_prov = False

        try:
            for idx, cand in enumerate(assessable_cands[:12], start=1):
                ext = ".png" if (cand.image_format or "png") != "jpeg" else ".jpg"
                img_path = work_dir / f"layer_{idx:02d}{ext}"
                img_path.write_bytes(cand.raw_bytes)
                img_res = self.image_engine.assess_image_path(
                    file_path=img_path,
                    file_id=context.file_id,
                    filename=f"{context.filename}::{cand.image_location}",
                    relative_path=f"{context.relative_path}::{cand.image_location}",
                    detected_format=cand.image_format or "png",
                    file_location=cand.image_location or f"layer_{idx}",
                )
                if img_res.score_type == "direct_provenance_composite_indicator":
                    any_direct_prov = True
                layer_results.append(
                    {
                        "location": cand.image_location,
                        "width": cand.width,
                        "height": cand.height,
                        "status": img_res.assessment_status.value,
                        "overall_score": img_res.overall_score,
                        "classification": img_res.classification.value if img_res.classification else None,
                        "red_flag": img_res.red_flag,
                        "summary": img_res.summary_message,
                    }
                )
                if img_res.assessment_status == AssessmentStatus.ASSESSED and img_res.overall_score is not None:
                    scores.append(img_res.overall_score)
                    if img_res.red_flag:
                        evidence.append(
                            EvidenceRecord(
                                evidence_type="design_embedded_visual_high_indicator",
                                evidence_description=(
                                    f"Extracted visual '{cand.image_location}' scored "
                                    f"{img_res.overall_score:.1f}% in image forensics (requires human review)."
                                ),
                                severity="high_indicator",
                                file_location=cand.image_location,
                                technical_details={"score": img_res.overall_score},
                            )
                        )
        finally:
            shutil.rmtree(work_dir, ignore_errors=True)

        if scores:
            # Prefer composite + mean across layers cleanly inside one correlation group
            mean_s = round(sum(scores) / len(scores), 2)
            max_s = round(max(scores), 2)
            metrics.append(
                MetricRecord(
                    metric_name="design_embedded_visual_forensics",
                    metric_category="embedded_visuals",
                    correlation_group="design_visual_forensics",
                    metric_value_num=mean_s,
                    metric_unit="%",
                    indicator_score=mean_s,
                    weight=1.4,
                    metric_interpretation=(
                        f"Assessed {len(scores)} extracted composite/layer raster image(s) "
                        f"(mean={mean_s:.1f}%, max={max_s:.1f}%)."
                    ),
                    evidence_description=(
                        f"{len(scores)} raster composite/layer image(s) evaluated via Image Forensics Engine."
                    ),
                    reliability="medium",
                    limitations=(
                        "Graphic design compositions often combine human typography/vectors with "
                        "photographs or synthetic elements; visual heuristics cannot prove authorship."
                    ),
                    detector_version=f"{self.image_engine.engine_name}:{self.image_engine.engine_version}",
                    contributes_to_score=True,
                    details={"layer_visual_results": layer_results},
                )
            )
        return metrics, evidence, layer_results, any_direct_prov

    def assess(self, context: AssessmentContext) -> FileAssessmentResult:
        started = utc_now()
        fmt = (context.detected_format or "").lower()
        ext = (context.original_extension or "").lower()

        if fmt in UNSUPPORTED_DESIGN_FORMATS or (fmt not in SUPPORTED_DESIGN_FORMATS and ext != ".psb"):
            return FileAssessmentResult(
                file_id=context.file_id,
                filename=context.filename,
                relative_path=context.relative_path,
                file_type=fmt or "design",
                file_category="source_design",
                engine_used=self.engine_name,
                engine_version=self.engine_version,
                assessment_status=AssessmentStatus.NOT_ASSESSABLE,
                evidence_sufficiency=AssessmentStatus.NOT_ASSESSABLE,
                sufficiency_reason=f"Proprietary design format '{fmt.upper()}' cannot be reliably parsed read-only.",
                summary_message=NOT_ASSESSABLE_MESSAGE,
                limitations=[f"No reliable read-only parser available for '{fmt.upper()}'."],
                started_at=started,
                completed_at=utc_now(),
            )

        if context.is_corrupted or not context.file_path.is_file():
            return FileAssessmentResult(
                file_id=context.file_id,
                filename=context.filename,
                relative_path=context.relative_path,
                file_type=fmt,
                file_category="source_design",
                engine_used=self.engine_name,
                engine_version=self.engine_version,
                assessment_status=AssessmentStatus.ASSESSMENT_FAILED,
                evidence_sufficiency=AssessmentStatus.ASSESSMENT_FAILED,
                sufficiency_reason="Design project file is corrupted or missing.",
                summary_message="Assessment failed: unable to read design file.",
                error_message=context.corrupted_reason or "Corrupted or missing design file.",
                limitations=["A failed assessment is NOT a negative AI-generation result."],
                started_at=started,
                completed_at=utc_now(),
            )

        metrics: list[MetricRecord] = []
        evidence: list[EvidenceRecord] = []
        techniques: list[str] = []
        limitations: list[str] = [
            "A flattened design is NOT treated as AI-generated, and a heavily layered design is NOT proof of human creation.",
            "Composite indicator scores are not calibrated probabilities and require human evaluator review.",
        ]
        detectors: list[DetectorInfo] = [
            DetectorInfo(
                detector_name="local_design_project_inspector",
                model_version=self.engine_version,
                architecture="Read-only binary/XML design-project parser + ImageAssessmentEngine for extracted visuals",
                intended_use="Layered design provenance, structure inspection, and embedded-visual forensic screening",
                supported_formats=sorted(SUPPORTED_DESIGN_FORMATS),
                deployment_mode="local_forensic",
                is_calibrated_probability=False,
                configured=True,
                interpretation="Inspected design project structure and extracted available raster layers/composites.",
                known_limitations=list(limitations),
            )
        ]

        ai_prov_hints: list[str] = []
        extracted_candidates: list[Any] = []
        extra_meta: dict[str, Any] = {}

        try:
            # --- PSD / PSB ---
            if fmt in ("psd", "psb") or ext == ".psb":
                techniques.append("Read-only PSD 8BPS/8BIM Header, Layer, Mask & Metadata Parsing")
                psd = inspect_psd_structure(context.file_path)
                if psd.is_psb:
                    return FileAssessmentResult(
                        file_id=context.file_id,
                        filename=context.filename,
                        relative_path=context.relative_path,
                        file_type="psb",
                        file_category="source_design",
                        engine_used=self.engine_name,
                        engine_version=self.engine_version,
                        assessment_status=AssessmentStatus.NOT_ASSESSABLE,
                        evidence_sufficiency=AssessmentStatus.NOT_ASSESSABLE,
                        sufficiency_reason=(
                            "Photoshop PSB (Large Document Format, version 2) is not supported for "
                            "safe read-only layer/raster decoding by the installed adapter."
                        ),
                        summary_message=NOT_ASSESSABLE_MESSAGE,
                        techniques_used=techniques,
                        limitations=psd.notes + limitations,
                        metadata={"psd_version": 2, "dimensions": [psd.width, psd.height]},
                        started_at=started,
                        completed_at=utc_now(),
                    )

                ai_prov_hints.extend(psd.ai_provenance_hints)
                metrics.append(
                    MetricRecord(
                        metric_name="psd_layer_structure_summary",
                        metric_category="layer_structure",
                        correlation_group="observational_design",
                        metric_value_num=float(psd.layer_count),
                        metric_unit="layers",
                        metric_value_text=(
                            f"{psd.layer_count} layer(s) ({'flattened' if psd.is_flattened else 'layered'}), "
                            f"{psd.adjustment_layer_count} adjustment, {psd.smart_object_count} smart object(s), "
                            f"{psd.mask_count} mask(s), {psd.text_layer_count} text layer(s)"
                        ),
                        indicator_score=None,
                        weight=0.0,
                        metric_interpretation=(
                            "Observable PSD layer hierarchy. Neither flattened layers nor complex "
                            "layer stacks prove AI generation or human authorship."
                        ),
                        evidence_description=(
                            f"Canvas {psd.width}×{psd.height} ({psd.bit_depth}-bit), "
                            f"layers={psd.layer_count}, XMP={psd.has_xmp}, ICC={psd.has_icc}, C2PA={psd.c2pa_present}."
                        ),
                        reliability="observational",
                        limitations="Layer structure is strictly informational context and does not affect score.",
                        detector_version="local_psd_parser_1.0.0",
                        contributes_to_score=False,
                        details={
                            "width": psd.width,
                            "height": psd.height,
                            "bit_depth": psd.bit_depth,
                            "is_flattened": psd.is_flattened,
                            "layer_count": psd.layer_count,
                            "adjustment_layer_count": psd.adjustment_layer_count,
                            "smart_object_count": psd.smart_object_count,
                            "mask_count": psd.mask_count,
                            "text_layer_count": psd.text_layer_count,
                            "group_count": psd.group_count,
                            "software_tags": psd.software_tags,
                            "layers_preview": [
                                {
                                    "name": l.name,
                                    "type": l.layer_type,
                                    "blend_mode": l.blend_mode,
                                    "visible": l.visible,
                                    "has_mask": l.has_mask,
                                }
                                for l in psd.layers[:25]
                            ],
                        },
                    )
                )
                extra_meta["psd_structure"] = {
                    "width": psd.width,
                    "height": psd.height,
                    "layer_count": psd.layer_count,
                    "is_flattened": psd.is_flattened,
                    "adjustment_layer_count": psd.adjustment_layer_count,
                    "smart_object_count": psd.smart_object_count,
                    "mask_count": psd.mask_count,
                }
                extracted_candidates = extract_psd_images(
                    file_path=context.file_path,
                    parent_file_id=context.file_id,
                    parent_original_path=context.relative_path,
                    parent_final_path=context.relative_path,
                    key_prefix=f"s5_{context.file_id}",
                    max_images=12,
                )

            # --- KRA (Krita ZIP) ---
            elif fmt == "kra":
                techniques.append("Read-only Krita (.kra) XML Layer Inspection & Merged Image Forensics")
                layer_names: list[str] = []
                with zipfile.ZipFile(context.file_path, "r") as zf:
                    if "maindoc.xml" in zf.namelist():
                        root = ET.fromstring(zf.read("maindoc.xml"))
                        for elem in root.iter():
                            if elem.tag.lower().endswith("layer"):
                                lname = elem.attrib.get("name")
                                if lname:
                                    layer_names.append(lname)
                metrics.append(
                    MetricRecord(
                        metric_name="kra_layer_structure_summary",
                        metric_category="layer_structure",
                        correlation_group="observational_design",
                        metric_value_num=float(len(layer_names)),
                        metric_unit="layers",
                        metric_value_text=f"{len(layer_names)} layer(s) parsed from Krita maindoc.xml",
                        indicator_score=None,
                        weight=0.0,
                        metric_interpretation="Observable Krita layer hierarchy (observational only).",
                        evidence_description=f"Layers: {', '.join(layer_names[:10]) or 'none listed'}.",
                        reliability="observational",
                        limitations="Layer count does not prove human or AI authorship.",
                        detector_version="local_kra_parser_1.0.0",
                        contributes_to_score=False,
                        details={"layer_names": layer_names[:30]},
                    )
                )
                extracted_candidates = extract_kra_images(
                    file_path=context.file_path,
                    parent_file_id=context.file_id,
                    parent_original_path=context.relative_path,
                    parent_final_path=context.relative_path,
                    key_prefix=f"s5_{context.file_id}",
                )

            # --- AI (Adobe Illustrator) ---
            elif fmt == "ai":
                techniques.append("Read-only Illustrator (.ai) PDF-Stream & XMP/C2PA Inspection")
                raw = context.file_path.read_bytes()[: 10 * 1024 * 1024]
                has_xmp, xmp_tools, xmp_ai = extract_xmp_info(raw)
                prov = inspect_c2pa_and_iptc_bytes(raw)
                ai_prov_hints.extend(xmp_ai + prov.c2pa_ai_assertions + prov.iptc_digital_source_types)
                extracted_candidates = extract_ai_images(
                    file_path=context.file_path,
                    parent_file_id=context.file_id,
                    parent_original_path=context.relative_path,
                    parent_final_path=context.relative_path,
                    key_prefix=f"s5_{context.file_id}",
                    max_images=12,
                )
                if not any(c.assessable for c in extracted_candidates) and not ai_prov_hints:
                    return FileAssessmentResult(
                        file_id=context.file_id,
                        filename=context.filename,
                        relative_path=context.relative_path,
                        file_type="ai",
                        file_category="source_design",
                        engine_used=self.engine_name,
                        engine_version=self.engine_version,
                        assessment_status=AssessmentStatus.NOT_ASSESSABLE,
                        evidence_sufficiency=AssessmentStatus.NOT_ASSESSABLE,
                        sufficiency_reason=(
                            "Adobe Illustrator (.ai) file contains pure vector/proprietary artwork "
                            "without extractable embedded raster images or AI provenance metadata."
                        ),
                        summary_message=NOT_ASSESSABLE_MESSAGE,
                        techniques_used=techniques,
                        limitations=[
                            "Vector path geometry inside proprietary .ai files cannot be reliably assessed for AI generation."
                        ],
                        metadata={"has_xmp": has_xmp, "xmp_tools": xmp_tools},
                        started_at=started,
                        completed_at=utc_now(),
                    )

            # --- XCF (GIMP) ---
            elif fmt == "xcf":
                head = context.file_path.read_bytes()[:64]
                if not head.startswith(b"gimp xcf "):
                    raise ValueError("Invalid GIMP XCF signature.")
                ver = head[9:14].split(b"\x00", 1)[0].decode("ascii", errors="ignore")
                w, h = struct.unpack_from(">II", head, 14) if len(head) >= 22 else (0, 0)
                return FileAssessmentResult(
                    file_id=context.file_id,
                    filename=context.filename,
                    relative_path=context.relative_path,
                    file_type="xcf",
                    file_category="source_design",
                    engine_used=self.engine_name,
                    engine_version=self.engine_version,
                    assessment_status=AssessmentStatus.NOT_ASSESSABLE,
                    evidence_sufficiency=AssessmentStatus.NOT_ASSESSABLE,
                    sufficiency_reason=(
                        f"GIMP XCF header parsed ({ver}, {w}×{h}), but full XCF layer/tile raster "
                        "decoding is not available in this read-only runtime."
                    ),
                    summary_message=NOT_ASSESSABLE_MESSAGE,
                    techniques_used=["Read-only GIMP XCF Header Inspection"],
                    limitations=["GIMP XCF pixel tile decoding requires libgimp/GIMP runtime."],
                    metadata={"xcf_version": ver, "dimensions": [w, h]},
                    started_at=started,
                    completed_at=utc_now(),
                )
        except Exception as exc:
            return FileAssessmentResult(
                file_id=context.file_id,
                filename=context.filename,
                relative_path=context.relative_path,
                file_type=fmt,
                file_category="source_design",
                engine_used=self.engine_name,
                engine_version=self.engine_version,
                assessment_status=AssessmentStatus.ASSESSMENT_FAILED,
                evidence_sufficiency=AssessmentStatus.ASSESSMENT_FAILED,
                sufficiency_reason=f"Design project parsing failed: {exc}",
                summary_message="Assessment failed: corrupted or malformed design project file.",
                error_message=f"{exc.__class__.__name__}: {exc}",
                limitations=["A failed assessment is NOT a negative AI-generation result."],
                started_at=started,
                completed_at=utc_now(),
            )

        # Evaluate extracted raster visuals
        vis_metrics, vis_evidence, vis_results, vis_direct_prov = self._assess_extracted_candidates(
            extracted_candidates, context
        )
        if vis_results:
            techniques.append("Extracted Composite/Layer Image Forensics")
            metrics.extend(vis_metrics)
            evidence.extend(vis_evidence)
            extra_meta["extracted_visuals"] = vis_results

        has_direct_ai_prov = bool(ai_prov_hints) or vis_direct_prov
        if ai_prov_hints:
            metrics.append(
                MetricRecord(
                    metric_name="design_ai_provenance_metadata",
                    metric_category="metadata_provenance",
                    correlation_group="ai_provenance_metadata",
                    metric_value_text="; ".join(ai_prov_hints[:4]),
                    indicator_score=84.0,
                    weight=2.1,
                    metric_interpretation=(
                        "Explicit generative-AI provenance metadata or layer/XMP indicator found "
                        "in design project file (requires human review)."
                    ),
                    evidence_description="; ".join(ai_prov_hints[:4]),
                    reliability="high",
                    limitations="Metadata and layer names can be edited or inherited from stock assets.",
                    detector_version="local_design_provenance_1.0.0",
                    contributes_to_score=True,
                    details={"ai_provenance_hints": ai_prov_hints},
                )
            )
            for hit in ai_prov_hints:
                evidence.append(
                    EvidenceRecord(
                        evidence_type="design_ai_provenance",
                        evidence_description=hit,
                        severity="high_indicator",
                        file_location=f"{fmt}:metadata",
                    )
                )

        agg = aggregate_metrics(
            metrics,
            red_flag_threshold=self.settings.ai_assessment_red_flag_threshold,
            has_direct_ai_provenance=has_direct_ai_prov,
        )
        sufficiency = evaluate_evidence_sufficiency(
            metrics=metrics,
            aggregation=agg,
            min_independent_groups=1,
            allow_single_high_reliability=True,
            domain_note=(
                "No decodable composite/layer visuals or explicit AI provenance metadata were "
                "available to compute a defensible score."
            ),
        )

        if not sufficiency.allow_score:
            return FileAssessmentResult(
                file_id=context.file_id,
                filename=context.filename,
                relative_path=context.relative_path,
                file_type=fmt,
                file_category="source_design",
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
                detectors=detectors,
                limitations=limitations,
                summary_message=f"Design structure inspected; insufficient visual/provenance evidence for a score.",
                metadata=extra_meta,
                started_at=started,
                completed_at=utc_now(),
            )

        summary_msg = (
            f"Design project indicator score {agg.overall_score:.1f}% "
            f"({agg.classification.value if agg.classification else 'unclassified'}) "
            "derived from extracted composite/layer visuals and/or provenance metadata."
        )
        if agg.red_flag and agg.red_flag_warning:
            summary_msg = f"{agg.red_flag_warning} ({summary_msg})"

        return FileAssessmentResult(
            file_id=context.file_id,
            filename=context.filename,
            relative_path=context.relative_path,
            file_type=fmt,
            file_category="source_design",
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
            detectors=detectors,
            limitations=limitations,
            summary_message=summary_msg,
            metadata={
                **extra_meta,
                "scoring_groups": summarize_scoring_groups(agg),
                "scoring_notes": agg.scoring_notes,
            },
            started_at=started,
            completed_at=utc_now(),
        )
