from pathlib import Path
import shutil
import tempfile
from typing import Any

from app.core.config import Settings, get_settings
from app.models.stage5 import AssessmentStatus
from app.processing.ai_assessment.base import BaseAssessmentEngine
from app.processing.ai_assessment.confidence import evaluate_evidence_sufficiency
from app.processing.ai_assessment.image.engine import ImageAssessmentEngine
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
from app.processing.ai_assessment.three_d.blend_parser import inspect_blend_file
from app.processing.ai_assessment.three_d.formats import (
    inspect_fbx_file,
    inspect_gltf_or_glb,
    inspect_obj_file,
    inspect_stl_file,
)

SUPPORTED_3D_PARSED_FORMATS = frozenset({"blend", "obj", "stl", "glb", "gltf", "fbx"})
UNSUPPORTED_3D_FORMATS = frozenset({"zpr", "ztl", "c4d", "ma", "mb", "nom"})


class ThreeDAssessmentEngine(BaseAssessmentEngine):
    """
    File-specific 3D Model & Blender Project Assessment Engine.

    Strictly read-only: NEVER executes Blender scripts, macros, or arbitrary project code.
    Supports:
    - Blender (`.blend`): BHead + SDNA read-only parser for geometry, hierarchy, modifiers,
      materials/nodes, embedded scripts inventory, packed & external textures.
    - Wavefront OBJ (`.obj`), STL (`.stl`), glTF/GLB (`.gltf`/`.glb`), FBX (`.fbx`).
    - Explicitly marks proprietary/unsupported 3D formats (`.zpr`, `.ztl`, `.c4d`, `.ma`, `.mb`, `.nom`)
      as `not_assessable`.

    Philosophical safeguard:
    - Never uses polygon count, clean topology, procedural modifiers, or unusual object names
      as proof or standalone AI score.
    - Produces a numerical score ONLY when explicit AI-3D provenance markers AND/OR assessable
      packed/embedded raster textures provide defensible evidence; otherwise reports full structural
      observations with `insufficient_evidence` and `overall_score=None`.
    """

    engine_name = "three_d_structure_engine"
    display_name = "3D Model & Blender Forensics Engine"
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
        return set(SUPPORTED_3D_PARSED_FORMATS)

    def describe(self) -> EngineDescriptor:
        return EngineDescriptor(
            engine_name=self.engine_name,
            display_name=self.display_name,
            engine_version=self.engine_version,
            supported_file_types=sorted(SUPPORTED_3D_PARSED_FORMATS),
            availability="available",
            configuration_status=(
                "Read-only binary/text 3D parsers active for BLEND, OBJ, STL, GLB, glTF, FBX "
                "(zero script execution; packed textures delegated to Image Forensics Engine)."
            ),
            external_service_used=self.image_engine.describe().external_service_used,
            techniques=[
                "Read-only Blender BHead & DNA1 (SDNA) block/hierarchy/modifier/material inspection",
                "Mesh topology inspection (vertex/edge/face distributions, non-manifold & degenerate checks)",
                "Packed raster texture extraction (BLEND/GLB/glTF) delegated to Image Forensics Engine",
                "Generator & provenance metadata scanning (OBJ comments, STL headers, glTF asset, FBX creator)",
                "Read-only embedded script detection (strictly never executed)",
            ],
            known_limitations=[
                "No scientifically validated method exists to prove AI generation from 3D mesh topology, polygon count, or modifier stacks alone.",
                "Procedural modelling, high poly counts, clean quad topology, and remeshing are standard in human 3D workflows.",
                "Pure 3D meshes without explicit AI-generator provenance or packed textures return insufficient_evidence rather than a fabricated score.",
                "Proprietary 3D formats (.zpr, .ztl, .c4d, .ma, .mb, .nom) and Zstd-compressed .blend files are not safely parseable and return not_assessable.",
            ],
        )

    def _assess_embedded_textures(
        self,
        textures: list[tuple[str, bytes]],
        context: AssessmentContext,
    ) -> tuple[list[MetricRecord], list[EvidenceRecord], list[dict[str, Any]]]:
        """Run extracted packed/embedded 3D textures through the ImageAssessmentEngine."""
        if not textures:
            return [], [], []

        context.temp_dir.mkdir(parents=True, exist_ok=True)
        work_dir = Path(tempfile.mkdtemp(prefix="stage5_3d_tex_", dir=str(context.temp_dir)))
        texture_results: list[dict[str, Any]] = []
        metrics: list[MetricRecord] = []
        evidence: list[EvidenceRecord] = []
        assessed_scores: list[float] = []

        try:
            for idx, (loc, payload) in enumerate(textures[:12], start=1):
                ext = ".png"
                fmt = "png"
                if payload.startswith(b"\xff\xd8\xff"):
                    ext, fmt = ".jpg", "jpeg"
                elif payload.startswith(b"RIFF") and payload[8:12] == b"WEBP":
                    ext, fmt = ".webp", "webp"
                tex_path = work_dir / f"tex_{idx:02d}{ext}"
                tex_path.write_bytes(payload)

                img_res = self.image_engine.assess_image_path(
                    file_path=tex_path,
                    file_id=context.file_id,
                    filename=f"{context.filename}::{loc}",
                    relative_path=f"{context.relative_path}::{loc}",
                    detected_format=fmt,
                    file_location=loc,
                )
                texture_results.append(
                    {
                        "texture_location": loc,
                        "status": img_res.assessment_status.value,
                        "overall_score": img_res.overall_score,
                        "classification": img_res.classification.value if img_res.classification else None,
                        "red_flag": img_res.red_flag,
                        "summary": img_res.summary_message,
                    }
                )
                if img_res.assessment_status == AssessmentStatus.ASSESSED and img_res.overall_score is not None:
                    assessed_scores.append(img_res.overall_score)
                    if img_res.red_flag:
                        evidence.append(
                            EvidenceRecord(
                                evidence_type="embedded_3d_texture_high_indicator",
                                evidence_description=(
                                    f"Packed/embedded 3D texture '{loc}' scored {img_res.overall_score:.1f}% "
                                    "in image-forensics assessment (requires human review)."
                                ),
                                severity="high_indicator",
                                file_location=loc,
                                technical_details={"texture_score": img_res.overall_score},
                            )
                        )
                    else:
                        evidence.append(
                            EvidenceRecord(
                                evidence_type="embedded_3d_texture_assessed",
                                evidence_description=(
                                    f"Packed/embedded 3D texture '{loc}' assessed at {img_res.overall_score:.1f}%."
                                ),
                                severity="info",
                                file_location=loc,
                                technical_details={"texture_score": img_res.overall_score},
                            )
                        )
        finally:
            shutil.rmtree(work_dir, ignore_errors=True)

        if assessed_scores:
            mean_tex = round(sum(assessed_scores) / len(assessed_scores), 2)
            max_tex = round(max(assessed_scores), 2)
            metrics.append(
                MetricRecord(
                    metric_name="embedded_3d_textures_forensics",
                    metric_category="materials_textures",
                    correlation_group="embedded_3d_textures",
                    metric_value_num=mean_tex,
                    metric_unit="%",
                    indicator_score=mean_tex,
                    weight=1.3,
                    metric_interpretation=(
                        f"Assessed {len(assessed_scores)} packed/embedded raster texture(s) "
                        f"(mean={mean_tex:.1f}%, max={max_tex:.1f}%). Texture scores reflect "
                        "image-level indicators on textures, NOT direct proof of AI 3D geometry."
                    ),
                    evidence_description=(
                        f"{len(assessed_scores)} embedded 3D texture(s) evaluated via Image Forensics Engine."
                    ),
                    reliability="medium",
                    limitations=(
                        "AI-generated or stock textures may be applied to a hand-sculpted human 3D mesh, "
                        "and procedurally baked textures can trigger image-forensics heuristics."
                    ),
                    detector_version=f"{self.image_engine.engine_name}:{self.image_engine.engine_version}",
                    contributes_to_score=True,
                    details={"texture_results": texture_results},
                )
            )
        return metrics, evidence, texture_results

    def assess(self, context: AssessmentContext) -> FileAssessmentResult:
        started = utc_now()
        fmt = (context.detected_format or "").lower()

        if fmt in UNSUPPORTED_3D_FORMATS or fmt not in SUPPORTED_3D_PARSED_FORMATS:
            return FileAssessmentResult(
                file_id=context.file_id,
                filename=context.filename,
                relative_path=context.relative_path,
                file_type=fmt or "3d",
                file_category="model_3d",
                engine_used=self.engine_name,
                engine_version=self.engine_version,
                assessment_status=AssessmentStatus.NOT_ASSESSABLE,
                evidence_sufficiency=AssessmentStatus.NOT_ASSESSABLE,
                sufficiency_reason=(
                    f"3D format '{fmt.upper()}' does not have a safe read-only parser available "
                    "in this environment."
                ),
                summary_message=NOT_ASSESSABLE_MESSAGE,
                limitations=[
                    f"Proprietary/binary 3D format '{fmt.upper()}' cannot be safely parsed without executing third-party DCC software."
                ],
                started_at=started,
                completed_at=utc_now(),
            )

        if context.is_corrupted or not context.file_path.is_file():
            return FileAssessmentResult(
                file_id=context.file_id,
                filename=context.filename,
                relative_path=context.relative_path,
                file_type=fmt,
                file_category="model_3d",
                engine_used=self.engine_name,
                engine_version=self.engine_version,
                assessment_status=AssessmentStatus.ASSESSMENT_FAILED,
                evidence_sufficiency=AssessmentStatus.ASSESSMENT_FAILED,
                sufficiency_reason="3D project/model file is corrupted or unreadable.",
                summary_message="Assessment failed: unable to read 3D file.",
                error_message=context.corrupted_reason or "Corrupted or missing 3D file.",
                limitations=["A failed assessment is NOT a negative AI-generation result."],
                started_at=started,
                completed_at=utc_now(),
            )

        metrics: list[MetricRecord] = []
        evidence: list[EvidenceRecord] = []
        techniques: list[str] = []
        limitations: list[str] = [
            "Polygon count, mesh density, clean topology, procedural modifiers, and object naming conventions are strictly observational and NEVER prove AI generation.",
            "3D project files are inspected strictly read-only; embedded scripts or macros are never executed.",
        ]
        detectors: list[DetectorInfo] = [
            DetectorInfo(
                detector_name="local_3d_structure_inspector",
                model_version=self.engine_version,
                architecture="Read-only binary/ASCII 3D parser (BLEND BHead/SDNA, OBJ, STL, GLB/glTF, FBX) + packed texture forensics",
                intended_use="Read-only 3D provenance, scene-structure, and packed-texture auditing",
                supported_formats=sorted(SUPPORTED_3D_PARSED_FORMATS),
                deployment_mode="local_forensic",
                is_calibrated_probability=False,
                configured=True,
                interpretation="Inspected 3D project structure and metadata safely in read-only mode.",
                known_limitations=list(limitations),
            )
        ]

        ai_provenance_hints: list[str] = []
        packed_textures: list[tuple[str, bytes]] = []
        extra_meta: dict[str, Any] = {}

        try:
            if fmt == "blend":
                techniques.extend(
                    [
                        "Read-only Blender BHead & DNA1 (SDNA) Binary Parsing",
                        "Object Hierarchy, Collection & Mesh Reuse Inspection",
                        "Modifier Stack & Geometry Nodes Inspection",
                        "Material, Node Tree & Packed/External Texture Audit",
                    ]
                )
                b = inspect_blend_file(context.file_path)
                ai_provenance_hints = list(b.ai_provenance_hints)
                packed_textures = b.packed_textures
                limitations.extend(b.notes)

                # Observational structural metrics (contributes_to_score=False!)
                metrics.append(
                    MetricRecord(
                        metric_name="blend_project_metadata",
                        metric_category="project_metadata",
                        correlation_group="observational_3d",
                        metric_value_text=f"Blender {b.blender_version} ({b.pointer_size * 8}-bit, {b.endianness}-endian, compression={b.compression_type})",
                        indicator_score=None,
                        weight=0.0,
                        metric_interpretation=(
                            f"Valid Blender {b.blender_version} file with {len(b.scene_names)} scene(s), "
                            f"{len(b.object_names)} object(s), {len(b.collection_names)} collection(s)."
                        ),
                        evidence_description=f"Blender v{b.blender_version}, SDNA parsed={b.sdna_parsed}.",
                        reliability="observational",
                        limitations="Version and scene metadata are informational provenance context only.",
                        detector_version="local_blend_parser_1.0.0",
                        contributes_to_score=False,
                        details={
                            "blender_version": b.blender_version,
                            "block_counts": b.block_counts,
                            "scene_names": b.scene_names[:10],
                            "collection_names": b.collection_names[:15],
                            "embedded_scripts_count": len(b.embedded_script_names),
                        },
                    )
                )
                metrics.append(
                    MetricRecord(
                        metric_name="blend_geometry_topology_summary",
                        metric_category="geometry",
                        correlation_group="observational_3d",
                        metric_value_num=float(b.total_faces),
                        metric_unit="faces",
                        metric_value_text=f"{len(b.mesh_names)} mesh(es): {b.total_vertices} verts, {b.total_edges} edges, {b.total_faces} faces",
                        indicator_score=None,
                        weight=0.0,
                        metric_interpretation=(
                            "Observable mesh topology summary. Polygon/vertex count is NEVER treated "
                            "as an AI-generation indicator."
                        ),
                        evidence_description=(
                            f"Meshes={len(b.mesh_names)}, verts={b.total_vertices}, "
                            f"edges={b.total_edges}, faces={b.total_faces}, mesh_reuse={b.mesh_reuse_count}."
                        ),
                        reliability="observational",
                        limitations="High or low polygon counts occur in both human and AI workflows.",
                        detector_version="local_blend_parser_1.0.0",
                        contributes_to_score=False,
                        details={
                            "mesh_count": len(b.mesh_names),
                            "mesh_stats": b.mesh_stats[:20],
                            "mesh_reuse_count": b.mesh_reuse_count,
                        },
                    )
                )
                metrics.append(
                    MetricRecord(
                        metric_name="blend_modifiers_and_construction",
                        metric_category="modifiers_construction",
                        correlation_group="observational_3d",
                        metric_value_text=(
                            ", ".join(b.detected_modifiers)
                            if b.detected_modifiers
                            else "No modifier structs detected"
                        ),
                        indicator_score=None,
                        weight=0.0,
                        metric_interpretation=(
                            "Observable modifier stack & procedural construction structure. "
                            "Procedural modifiers and Geometry Nodes are standard human authoring tools."
                        ),
                        evidence_description=(
                            f"Modifiers: {', '.join(b.detected_modifiers) if b.detected_modifiers else 'none detected'}; "
                            f"Geometry Nodes present={b.has_geometry_nodes}; "
                            f"Materials={len(b.material_names)}, NodeTrees={len(b.node_tree_names)}."
                        ),
                        reliability="observational",
                        limitations="Presence or absence of modifiers does not prove human or AI authorship.",
                        detector_version="local_blend_parser_1.0.0",
                        contributes_to_score=False,
                        details={
                            "detected_modifiers": b.detected_modifiers,
                            "has_geometry_nodes": b.has_geometry_nodes,
                            "material_names": b.material_names[:20],
                            "node_tree_names": b.node_tree_names[:20],
                            "packed_textures_count": len(b.packed_textures),
                            "external_texture_paths": b.external_texture_paths[:20],
                        },
                    )
                )
                if b.embedded_script_names:
                    evidence.append(
                        EvidenceRecord(
                            evidence_type="blend_embedded_scripts_detected",
                            evidence_description=(
                                f"Detected {len(b.embedded_script_names)} embedded text/script block(s) "
                                f"({', '.join(b.embedded_script_names[:5])}). Inspected strictly read-only "
                                "without executing any code."
                            ),
                            severity="info",
                            file_location="blend:TX_blocks",
                            technical_details={"script_names": b.embedded_script_names[:10]},
                        )
                    )
                extra_meta["blend_summary"] = {
                    "blender_version": b.blender_version,
                    "object_count": len(b.object_names),
                    "mesh_count": len(b.mesh_names),
                    "material_count": len(b.material_names),
                    "modifiers": b.detected_modifiers,
                    "packed_textures_count": len(b.packed_textures),
                    "external_texture_count": len(b.external_texture_paths),
                    "embedded_scripts_count": len(b.embedded_script_names),
                }
            else:
                techniques.append(f"Read-only {fmt.upper()} Geometry & Provenance Parsing")
                if fmt == "obj":
                    g = inspect_obj_file(context.file_path)
                elif fmt == "stl":
                    g = inspect_stl_file(context.file_path)
                elif fmt in ("glb", "gltf"):
                    g = inspect_gltf_or_glb(context.file_path)
                else:
                    g = inspect_fbx_file(context.file_path)

                ai_provenance_hints = list(g.ai_provenance_hints)
                packed_textures = g.embedded_textures
                limitations.extend(g.notes)

                metrics.append(
                    MetricRecord(
                        metric_name=f"{fmt}_geometry_and_metadata",
                        metric_category="geometry",
                        correlation_group="observational_3d",
                        metric_value_num=float(g.face_count),
                        metric_unit="faces",
                        metric_value_text=(
                            f"verts={g.vertex_count}, faces={g.face_count} "
                            f"(tri={g.triangle_count}, quad={g.quad_count}, ngon={g.ngon_count}), "
                            f"degenerate={g.degenerate_face_count}, non_manifold_edges={g.non_manifold_edge_count}"
                        ),
                        indicator_score=None,
                        weight=0.0,
                        metric_interpretation=(
                            "Observable 3D mesh topology and metadata characteristics. "
                            "Geometry counts and non-manifold edges alone do NOT prove AI generation."
                        ),
                        evidence_description=(
                            f"{fmt.upper()} parsed read-only: {g.vertex_count} vertices, {g.face_count} faces, "
                            f"{len(g.object_names)} objects/nodes, {len(g.embedded_textures)} embedded texture(s)."
                        ),
                        reliability="observational",
                        limitations=(
                            "Sculpting exports, decimation, and retopology routinely produce dense "
                            "triangulated meshes or occasional non-manifold edges in human workflows."
                        ),
                        detector_version=f"local_{fmt}_parser_1.0.0",
                        contributes_to_score=False,
                        details={
                            "generator_metadata": g.generator_metadata,
                            "object_names": g.object_names[:20],
                            "material_names": g.material_names[:20],
                            "has_uvs": g.has_uvs,
                            "has_normals": g.has_normals,
                            "degenerate_face_count": g.degenerate_face_count,
                            "non_manifold_edge_count": g.non_manifold_edge_count,
                            "duplicate_vertex_count": g.duplicate_vertex_count,
                            "external_texture_refs": g.external_texture_refs[:20],
                            "extra": g.extra,
                        },
                    )
                )
                extra_meta["model_summary"] = {
                    "format": fmt,
                    "vertex_count": g.vertex_count,
                    "face_count": g.face_count,
                    "generator_metadata": g.generator_metadata,
                    "embedded_textures_count": len(g.embedded_textures),
                }
        except ValueError as exc:
            # Handle Zstd-compressed .blend explicitly as not_assessable vs corrupted file as assessment_failed
            msg = str(exc)
            if "zstandard" in msg.lower():
                return FileAssessmentResult(
                    file_id=context.file_id,
                    filename=context.filename,
                    relative_path=context.relative_path,
                    file_type=fmt,
                    file_category="model_3d",
                    engine_used=self.engine_name,
                    engine_version=self.engine_version,
                    assessment_status=AssessmentStatus.NOT_ASSESSABLE,
                    evidence_sufficiency=AssessmentStatus.NOT_ASSESSABLE,
                    sufficiency_reason=msg,
                    summary_message=NOT_ASSESSABLE_MESSAGE,
                    limitations=[msg],
                    started_at=started,
                    completed_at=utc_now(),
                )
            return FileAssessmentResult(
                file_id=context.file_id,
                filename=context.filename,
                relative_path=context.relative_path,
                file_type=fmt,
                file_category="model_3d",
                engine_used=self.engine_name,
                engine_version=self.engine_version,
                assessment_status=AssessmentStatus.ASSESSMENT_FAILED,
                evidence_sufficiency=AssessmentStatus.ASSESSMENT_FAILED,
                sufficiency_reason=f"3D file parsing failed: {msg}",
                summary_message="Assessment failed: corrupted or malformed 3D project file.",
                error_message=msg,
                limitations=["A failed assessment is NOT a negative AI-generation result."],
                started_at=started,
                completed_at=utc_now(),
            )
        except Exception as exc:
            return FileAssessmentResult(
                file_id=context.file_id,
                filename=context.filename,
                relative_path=context.relative_path,
                file_type=fmt,
                file_category="model_3d",
                engine_used=self.engine_name,
                engine_version=self.engine_version,
                assessment_status=AssessmentStatus.ASSESSMENT_FAILED,
                evidence_sufficiency=AssessmentStatus.ASSESSMENT_FAILED,
                sufficiency_reason="Unexpected error while safely parsing 3D file.",
                summary_message="Assessment failed while reading 3D file.",
                error_message=f"{exc.__class__.__name__}: {exc}",
                limitations=["A failed assessment is NOT a negative AI-generation result."],
                started_at=started,
                completed_at=utc_now(),
            )

        # Record explicit AI-3D generator provenance hints if genuinely found
        has_direct_ai_prov = bool(ai_provenance_hints)
        if has_direct_ai_prov:
            metrics.append(
                MetricRecord(
                    metric_name="three_d_ai_generator_provenance",
                    metric_category="metadata_provenance",
                    correlation_group="ai_provenance_metadata",
                    metric_value_text="; ".join(ai_provenance_hints[:4]),
                    indicator_score=80.0,
                    weight=2.0,
                    metric_interpretation=(
                        "Explicit AI 3D generator metadata or naming signatures detected in 3D file "
                        "headers/objects. Strong indicator requiring human verification."
                    ),
                    evidence_description="; ".join(ai_provenance_hints[:4]),
                    reliability="high",
                    limitations=(
                        "Object/generator strings can be renamed or come from third-party base meshes; "
                        "human evaluation of the project is required."
                    ),
                    detector_version="local_3d_provenance_1.0.0",
                    contributes_to_score=True,
                    details={"ai_provenance_hints": ai_provenance_hints},
                )
            )
            for hint in ai_provenance_hints:
                evidence.append(
                    EvidenceRecord(
                        evidence_type="three_d_ai_generator_signature",
                        evidence_description=hint,
                        severity="high_indicator",
                        file_location=f"{fmt}:metadata",
                    )
                )

        # Assess packed/embedded textures if present
        tex_metrics, tex_evidence, tex_results = self._assess_embedded_textures(
            packed_textures, context
        )
        if tex_results:
            techniques.append("Packed/Embedded 3D Texture Image Forensics")
            metrics.extend(tex_metrics)
            evidence.extend(tex_evidence)
            extra_meta["embedded_textures"] = tex_results

        agg = aggregate_metrics(
            metrics,
            red_flag_threshold=self.settings.ai_assessment_red_flag_threshold,
            has_direct_ai_provenance=has_direct_ai_prov,
        )

        # For 3D files: allow a score when direct AI provenance is present OR packed textures
        # were assessed (at least 1 medium/high contributing group from textures/provenance),
        # while pure untextured geometry with no provenance MUST return insufficient_evidence!
        sufficiency = evaluate_evidence_sufficiency(
            metrics=metrics,
            aggregation=agg,
            min_independent_groups=1,
            allow_single_high_reliability=True,
            domain_note=(
                "Observable 3D geometry, hierarchy, and modifiers were inspected read-only, "
                "but no direct AI provenance or assessable packed raster textures were present. "
                "Geometry alone cannot support a defensible AI-generation percentage."
            ),
        )

        if not sufficiency.allow_score:
            return FileAssessmentResult(
                file_id=context.file_id,
                filename=context.filename,
                relative_path=context.relative_path,
                file_type=fmt,
                file_category="model_3d",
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
                summary_message=(
                    f"3D structure inspected read-only; insufficient AI-specific evidence to assign a percentage score."
                ),
                metadata=extra_meta,
                started_at=started,
                completed_at=utc_now(),
            )

        summary_msg = (
            f"3D project indicator score {agg.overall_score:.1f}% "
            f"({agg.classification.value if agg.classification else 'unclassified'}) "
            "based on provenance and/or packed raster texture forensics (not proof of AI geometry)."
        )
        if agg.red_flag and agg.red_flag_warning:
            summary_msg = f"{agg.red_flag_warning} ({summary_msg})"

        return FileAssessmentResult(
            file_id=context.file_id,
            filename=context.filename,
            relative_path=context.relative_path,
            file_type=fmt,
            file_category="model_3d",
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
