from dataclasses import dataclass
from pathlib import PurePosixPath
import re

from app.processing.inspection.file_inspector import InspectedFile
from app.rules.models import CompetitionConfig, DeliverableRequirement

_SCREENSHOT_TOKENS = (
    "screenshot",
    "screen_shot",
    "screen-shot",
    "screen",
    "stage",
    "wip",
    "progress",
    "interval",
    "timestamp",
    "daily",
    "step",
    "laptop",
    "proof_ss",
)
_SCREENSHOT_REGEX = re.compile(r"(^|[_\-\s/])ss([_\-\s]?\d+)?([_\-\s/.]|$)", re.IGNORECASE)

_WRITEUP_TOKENS = (
    "writeup",
    "write_up",
    "write-up",
    "description",
    "desc",
    "concept",
    "essay",
    "summary",
    "story",
    "brief",
    "readme",
    "report",
    "notes",
    "statement",
)

_RAW_DIR_TOKENS = ("raw", "source", "sources", "src", "project", "editable", "working")
_SCREENSHOT_DIR_TOKENS = ("screenshot", "screenshots", "stages", "stage", "progress", "wip", "daily")
_ORTHO_TOKENS = ("iso", "isometric", "front", "side", "top", "ortho", "orthographic", "clay", "view")
_CREATIVE_RENDER_TOKENS = ("creative", "beauty", "closeup", "close_up", "detail", "angle", "turntable", "extra")
_FINAL_TOKENS = ("final", "artwork", "output", "submission", "export", "poster", "design", "draft", "master")
_ALPHA_VIDEO_TOKENS = ("alpha", "brush", "proof", "map")

SOURCE_DESIGN_EXTENSIONS = frozenset(
    {".psd", ".psb", ".ai", ".eps", ".xcf", ".kra", ".fig", ".xd", ".indd", ".cdr", ".afdesign", ".afphoto"}
)
MODEL_3D_EXTENSIONS = frozenset(
    {".blend", ".ztl", ".zpr", ".obj", ".fbx", ".stl", ".glb", ".gltf", ".ma", ".mb", ".c4d", ".nom", ".3ds", ".dae", ".hip"}
)


@dataclass
class DeliverableClassification:
    deliverable: DeliverableRequirement | None
    deliverable_id: str
    deliverable_name: str | None
    confidence: str  # high | medium | low | unknown
    rationale: str


def _path_tokens(relative_path: str) -> tuple[str, list[str], str]:
    posix = PurePosixPath(relative_path.replace("\\", "/"))
    dir_parts = [p.lower() for p in posix.parts[:-1]]
    stem = posix.stem.lower()
    full_lower = relative_path.lower()
    return full_lower, dir_parts, stem


def _has_any_token(text: str, tokens: tuple[str, ...]) -> bool:
    return any(tok in text for tok in tokens)


def _is_screenshot_like(full_lower: str, dir_parts: list[str], stem: str) -> bool:
    if any(_has_any_token(d, _SCREENSHOT_DIR_TOKENS) for d in dir_parts):
        return True
    if _has_any_token(stem, _SCREENSHOT_TOKENS):
        return True
    if _SCREENSHOT_REGEX.search(full_lower):
        return True
    return False


def _is_in_raw_dir(dir_parts: list[str]) -> bool:
    return any(_has_any_token(d, _RAW_DIR_TOKENS) for d in dir_parts)


def _deliverable_role(deliverable: DeliverableRequirement) -> str:
    """Infer semantic deliverable role purely from rulebook deliverable definition fields."""
    did = deliverable.deliverable_id.lower()
    text = f"{did} {deliverable.name.lower()} {deliverable.description.lower()}"
    perms = set(deliverable.permitted_extensions)

    if ".zip" in perms and ("zip" in did or "archive" in text):
        return "archive"
    if "screenshot" in did or "screenshot" in deliverable.name.lower() or "stage" in did:
        return "screenshot"
    if "alpha_map" in did or ("video" in text and "proof" in text):
        return "video_proof"
    if "animation" in did or ".mp4" in perms:
        return "final_video"
    if "write_up" in did or "description" in did or ".pdf" in perms:
        return "document"
    if "raw_3d_model" in did or "3d model" in deliverable.name.lower():
        return "model_3d"
    if "original_psd" in did or "original_software" in did or ".psd" in perms or ".ai" in perms:
        return "source_software"
    if "orthographic" in did or "isometric" in did:
        return "ortho_render"
    if "creative" in did and "render" in text:
        return "creative_render"
    if "final_jpeg" in did or "final_image" in did or ".jpeg" in perms:
        return "final_image"
    return "other"


class DeliverableClassifier:
    """
    Modular classifier matching an inspected file to one of the competition's
    rulebook-defined deliverables using path structure, filename, signature, and metadata.
    """

    def classify(
        self,
        config: CompetitionConfig,
        inspected: InspectedFile,
    ) -> DeliverableClassification:
        full_lower, dir_parts, stem = _path_tokens(inspected.relative_path)
        ext = inspected.original_extension.lower()
        cat = inspected.file_category
        fmt = inspected.detected_format

        screenshot_like = _is_screenshot_like(full_lower, dir_parts, stem)
        in_raw_dir = _is_in_raw_dir(dir_parts)
        is_final_named = _has_any_token(stem, _FINAL_TOKENS)
        is_writeup_named = _has_any_token(stem, _WRITEUP_TOKENS)

        scored: list[tuple[int, DeliverableRequirement, str]] = []

        for deliverable in config.file_formats.deliverables:
            role = _deliverable_role(deliverable)
            score = 0
            reasons: list[str] = []

            if role == "archive":
                if cat == "archive" or ext == ".zip":
                    score += 85
                    reasons.append("Archive container matches submission ZIP deliverable")

            elif role == "source_software":
                if ext in deliverable.permitted_extensions or (
                    fmt in ("psd", "ai") and f".{fmt}" in deliverable.permitted_extensions
                ):
                    score += 95
                    reasons.append(f"Format/extension matches explicit source deliverable ({deliverable.permitted_extensions})")
                elif cat == "source_design" or ext in SOURCE_DESIGN_EXTENSIONS:
                    score += 80
                    reasons.append(f"Editable design source file ({ext or fmt}) matches original software deliverable")
                elif config.file_formats.software_dependent_source_allowed and (
                    cat == "model_3d" or ext in MODEL_3D_EXTENSIONS
                ):
                    score += 80
                    reasons.append(f"3D/native software project file ({ext or fmt}) matches software-dependent source deliverable")
                if score > 0 and in_raw_dir:
                    score += 10
                    reasons.append("Located inside raw/source folder")

            elif role == "model_3d":
                if cat == "model_3d" or ext in MODEL_3D_EXTENSIONS:
                    score += 92
                    reasons.append(f"3D model format ({ext or fmt}) matches raw 3D model deliverable")

            elif role == "document":
                if cat in ("document", "text"):
                    score += 75
                    reasons.append(f"Document/text file ({fmt or ext}) matches write-up/description deliverable")
                    if is_writeup_named:
                        score += 20
                        reasons.append("Filename indicates write-up/description")
                    if ext in deliverable.permitted_extensions or (
                        fmt == "pdf" and ".pdf" in deliverable.permitted_extensions
                    ):
                        score += 10
                        reasons.append("Matches explicit document format requirement")
                elif is_writeup_named and cat == "unknown":
                    score += 45
                    reasons.append("Filename indicates write-up/description")

            elif role == "final_video":
                if cat == "video":
                    score += 90
                    reasons.append(f"Video file ({fmt or ext}) matches final animation deliverable")
                    if is_final_named or "anim" in stem:
                        score += 10
                        reasons.append("Filename indicates final animation")

            elif role == "video_proof":
                if cat == "video":
                    score += 78
                    reasons.append(f"Video file ({fmt or ext}) matches video proof deliverable")
                    if _has_any_token(full_lower, _ALPHA_VIDEO_TOKENS):
                        score += 18
                        reasons.append("Path/filename mentions alpha map or proof")

            elif role == "screenshot":
                if cat == "image":
                    if screenshot_like:
                        score += 88
                        reasons.append("Image path/filename indicates progress/stage screenshot")
                        if "daily" in deliverable.deliverable_id.lower() and "daily" in full_lower:
                            score += 10
                            reasons.append("Path/filename specifically indicates daily screenshot")
                    elif in_raw_dir and deliverable.packaging_location == "zip_raw_subfolder" and not is_final_named:
                        score += 72
                        reasons.append("Image located in raw-files subfolder matches stage screenshots requirement")

            elif role == "ortho_render":
                if cat == "image" and not screenshot_like:
                    if _has_any_token(full_lower, _ORTHO_TOKENS):
                        score += 88
                        reasons.append("Image filename/path matches required orthographic/isometric render view")
                    elif "render" in full_lower and not _has_any_token(full_lower, _CREATIVE_RENDER_TOKENS):
                        score += 72
                        reasons.append("Image filename/path indicates 3D render")

            elif role == "creative_render":
                if cat == "image" and not screenshot_like:
                    if _has_any_token(full_lower, _CREATIVE_RENDER_TOKENS):
                        score += 86
                        reasons.append("Image filename/path matches optional creative angle render")
                    elif not _has_any_token(full_lower, _ORTHO_TOKENS):
                        score += 52
                        reasons.append("Unlabeled non-screenshot image in sculpting submission")

            elif role == "final_image":
                if cat == "image" and not screenshot_like:
                    # Avoid misclassifying images placed inside raw/ subfolders unless clearly named final
                    if in_raw_dir and not is_final_named:
                        score += 35
                        reasons.append("Image inside raw subfolder (lower confidence for final export)")
                    else:
                        score += 78
                        reasons.append("Non-screenshot raster image matches final image deliverable")
                        if is_final_named:
                            score += 15
                            reasons.append("Filename indicates final deliverable")
                        if deliverable.packaging_location == "zip_root" and len(dir_parts) <= 1:
                            score += 8
                            reasons.append("Located near submission root")

            if score > 0:
                scored.append((score, deliverable, "; ".join(reasons)))

        if not scored:
            return DeliverableClassification(
                deliverable=None,
                deliverable_id="unknown",
                deliverable_name=None,
                confidence="unknown",
                rationale=(
                    f"File '{inspected.relative_path}' (category={cat}, format={fmt}) could not be "
                    f"confidently matched to any rulebook deliverable for {config.display_name}."
                ),
            )

        scored.sort(key=lambda item: item[0], reverse=True)
        best_score, best_deliverable, rationale = scored[0]

        if best_score < 50:
            return DeliverableClassification(
                deliverable=None,
                deliverable_id="unknown",
                deliverable_name=None,
                confidence="unknown",
                rationale=(
                    f"Low classification confidence (score={best_score}) for '{inspected.relative_path}'; "
                    "treating deliverable category as unknown to prevent arbitrary conversion."
                ),
            )

        confidence = "high" if best_score >= 85 else "medium" if best_score >= 65 else "low"
        return DeliverableClassification(
            deliverable=best_deliverable,
            deliverable_id=best_deliverable.deliverable_id,
            deliverable_name=best_deliverable.name,
            confidence=confidence,
            rationale=rationale,
        )
