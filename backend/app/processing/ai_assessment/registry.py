from typing import Any

from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.models.stage5 import AIAssessmentEngineRecord
from app.processing.ai_assessment.base import BaseAssessmentEngine
from app.processing.ai_assessment.code.engine import (
    SUPPORTED_CODE_EXTENSIONS,
    CodeAssessmentEngine,
)
from app.processing.ai_assessment.design.engine import (
    SUPPORTED_DESIGN_FORMATS,
    UNSUPPORTED_DESIGN_FORMATS,
    DesignProjectAssessmentEngine,
)
from app.processing.ai_assessment.documents.engine import (
    SUPPORTED_DOCUMENT_FORMATS,
    DocumentAssessmentEngine,
)
from app.processing.ai_assessment.image.detectors import ImageAIDetector
from app.processing.ai_assessment.image.engine import (
    SUPPORTED_RASTER_FORMATS,
    ImageAssessmentEngine,
)
from app.processing.ai_assessment.models import EngineDescriptor
from app.processing.ai_assessment.three_d.engine import (
    SUPPORTED_3D_PARSED_FORMATS,
    UNSUPPORTED_3D_FORMATS,
    ThreeDAssessmentEngine,
)
from app.processing.ai_assessment.video.engine import (
    SUPPORTED_VIDEO_FORMATS,
    VideoAssessmentEngine,
)


class AssessmentEngineRegistry:
    """
    Central strategy registry mapping detected formats & extensions to file-specific
    AI assessment engines and exposing readiness / limitations transparently.
    """

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        image_detectors: list[ImageAIDetector] | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.image_engine = ImageAssessmentEngine(
            settings=self.settings,
            detectors=image_detectors,
        )
        self.video_engine = VideoAssessmentEngine(
            settings=self.settings,
            image_engine=self.image_engine,
        )
        self.three_d_engine = ThreeDAssessmentEngine(
            settings=self.settings,
            image_engine=self.image_engine,
        )
        self.design_engine = DesignProjectAssessmentEngine(
            settings=self.settings,
            image_engine=self.image_engine,
        )
        self.document_engine = DocumentAssessmentEngine(
            settings=self.settings,
            image_engine=self.image_engine,
        )
        self.code_engine = CodeAssessmentEngine(settings=self.settings)

        self._engines: list[BaseAssessmentEngine] = [
            self.image_engine,
            self.video_engine,
            self.three_d_engine,
            self.design_engine,
            self.document_engine,
            self.code_engine,
        ]

    @property
    def engines(self) -> list[BaseAssessmentEngine]:
        return list(self._engines)

    def resolve_engine(
        self,
        *,
        detected_format: str,
        original_extension: str,
    ) -> tuple[BaseAssessmentEngine | None, str]:
        """
        Route a file to its dedicated file-specific engine.
        Returns (engine_or_None, resolved_format_label).
        """
        fmt = (detected_format or "").strip().lower()
        ext = (original_extension or "").strip().lower()
        if ext and not ext.startswith("."):
            ext = f".{ext}"

        # 1. Explicit code/structured extensions take precedence over generic 'txt'/'unknown'
        if ext in SUPPORTED_CODE_EXTENSIONS:
            return self.code_engine, SUPPORTED_CODE_EXTENSIONS[ext]

        # 2. Explicit PSB check
        if ext == ".psb" or fmt == "psb":
            return self.design_engine, "psb"

        # 3. Raster images
        if fmt in SUPPORTED_RASTER_FORMATS:
            return self.image_engine, fmt

        # 4. Videos
        if fmt in SUPPORTED_VIDEO_FORMATS:
            return self.video_engine, fmt

        # 5. 3D models & Blender
        if fmt in SUPPORTED_3D_PARSED_FORMATS or fmt in UNSUPPORTED_3D_FORMATS:
            return self.three_d_engine, fmt

        # 6. Layered design projects
        if fmt in SUPPORTED_DESIGN_FORMATS or fmt in UNSUPPORTED_DESIGN_FORMATS:
            return self.design_engine, fmt

        # 7. Documents
        if fmt in SUPPORTED_DOCUMENT_FORMATS:
            return self.document_engine, fmt

        # 8. Fallback extension matching when magic returned 'unknown' or 'corrupted'
        ext_map = {
            ".jpg": (self.image_engine, "jpeg"),
            ".jpeg": (self.image_engine, "jpeg"),
            ".png": (self.image_engine, "png"),
            ".webp": (self.image_engine, "webp"),
            ".bmp": (self.image_engine, "bmp"),
            ".tiff": (self.image_engine, "tiff"),
            ".tif": (self.image_engine, "tiff"),
            ".gif": (self.image_engine, "gif"),
            ".heic": (self.image_engine, "heif"),
            ".heif": (self.image_engine, "heif"),
            ".avif": (self.image_engine, "avif"),
            ".mp4": (self.video_engine, "mp4"),
            ".mov": (self.video_engine, "mov"),
            ".avi": (self.video_engine, "avi"),
            ".mkv": (self.video_engine, "mkv"),
            ".webm": (self.video_engine, "webm"),
            ".pdf": (self.document_engine, "pdf"),
            ".docx": (self.document_engine, "docx"),
            ".odt": (self.document_engine, "odt"),
            ".rtf": (self.document_engine, "rtf"),
            ".txt": (self.document_engine, "txt"),
            ".doc": (self.document_engine, "doc"),
            ".blend": (self.three_d_engine, "blend"),
            ".obj": (self.three_d_engine, "obj"),
            ".stl": (self.three_d_engine, "stl"),
            ".glb": (self.three_d_engine, "glb"),
            ".gltf": (self.three_d_engine, "gltf"),
            ".fbx": (self.three_d_engine, "fbx"),
            ".zpr": (self.three_d_engine, "zpr"),
            ".ztl": (self.three_d_engine, "ztl"),
            ".c4d": (self.three_d_engine, "c4d"),
            ".ma": (self.three_d_engine, "ma"),
            ".mb": (self.three_d_engine, "mb"),
            ".nom": (self.three_d_engine, "nom"),
            ".psd": (self.design_engine, "psd"),
            ".kra": (self.design_engine, "kra"),
            ".ai": (self.design_engine, "ai"),
            ".xcf": (self.design_engine, "xcf"),
            ".fig": (self.design_engine, "fig"),
            ".xd": (self.design_engine, "xd"),
            ".indd": (self.design_engine, "indd"),
            ".eps": (self.design_engine, "eps"),
        }
        if ext in ext_map:
            return ext_map[ext]

        return None, fmt or ext.lstrip(".") or "unknown"

    def list_descriptors(self) -> list[EngineDescriptor]:
        return [engine.describe() for engine in self._engines]

    def health_summary(self) -> dict[str, Any]:
        descriptors = self.list_descriptors()
        external_enabled = bool(self.settings.ai_assessment_external_enabled)
        provider = (self.settings.ai_assessment_external_provider or "none").lower()
        detector_statuses = [
            {
                "detector_name": d.detector_name,
                "model_version": d.model_version,
                "deployment_mode": d.deployment_mode,
                "configured": d.is_configured()[0],
                "status_message": d.is_configured()[1],
                "is_calibrated_probability": d.is_calibrated_probability,
            }
            for d in self.image_engine.detectors
        ]
        available_count = sum(1 for d in descriptors if d.availability == "available")
        overall_status = (
            "healthy"
            if available_count == len(descriptors)
            else ("degraded" if available_count > 0 else "unhealthy")
        )
        return {
            "status": overall_status,
            "ai_assessment_enabled": bool(self.settings.ai_assessment_enabled),
            "auto_chain_after_stage2": bool(self.settings.ai_assessment_auto_chain_after_stage2),
            "red_flag_threshold": float(self.settings.ai_assessment_red_flag_threshold),
            "external_services_enabled": external_enabled,
            "external_provider": provider,
            "max_file_size_mb": int(self.settings.ai_assessment_max_file_size_mb),
            "per_file_timeout_seconds": int(self.settings.ai_assessment_per_file_timeout_seconds),
            "max_concurrency": int(self.settings.ai_assessment_max_concurrency),
            "engines_available": available_count,
            "engines_total": len(descriptors),
            "configured_detectors": detector_statuses,
            "engines": [d.to_dict() for d in descriptors],
        }

    def sync_to_database(self, db: Session) -> None:
        """Upsert live engine descriptors into `ai_assessment_engines` without storing secrets."""
        for desc in self.list_descriptors():
            rec = db.get(AIAssessmentEngineRecord, desc.engine_name)
            if rec is None:
                rec = AIAssessmentEngineRecord(
                    engine_name=desc.engine_name,
                    display_name=desc.display_name,
                    engine_version=desc.engine_version,
                    supported_file_types_json=desc.supported_file_types,
                    availability=desc.availability,
                    configuration_status=desc.configuration_status,
                    external_service_used=desc.external_service_used,
                    known_limitations_json=desc.known_limitations,
                    techniques_json=desc.techniques,
                )
                db.add(rec)
            else:
                rec.display_name = desc.display_name
                rec.engine_version = desc.engine_version
                rec.supported_file_types_json = desc.supported_file_types
                rec.availability = desc.availability
                rec.configuration_status = desc.configuration_status
                rec.external_service_used = desc.external_service_used
                rec.known_limitations_json = desc.known_limitations
                rec.techniques_json = desc.techniques
        db.flush()
