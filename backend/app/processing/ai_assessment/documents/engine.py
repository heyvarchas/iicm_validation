from pathlib import Path
import re
import shutil
import statistics
import tempfile
from typing import Any
import xml.etree.ElementTree as ET
import zipfile

from pypdf import PdfReader

from app.core.config import Settings, get_settings
from app.models.stage5 import AssessmentStatus
from app.processing.ai_assessment.base import BaseAssessmentEngine
from app.processing.ai_assessment.confidence import evaluate_evidence_sufficiency
from app.processing.ai_assessment.image.engine import ImageAssessmentEngine
from app.processing.ai_assessment.metadata.inspector import detect_ai_markers_in_text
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
from app.processing.image_extraction.documents import (
    extract_docx_images,
    extract_odt_images,
    extract_pdf_images,
    extract_pptx_images,
)

SUPPORTED_DOCUMENT_FORMATS = frozenset({"pdf", "docx", "odt", "rtf", "txt", "pptx", "doc"})

# Explicitly observational formulaic phrases (NEVER sufficient alone to assign a score!)
_FORMULAIC_PHRASES: tuple[str, ...] = (
    "in conclusion, it is important to note",
    "delve into the",
    "a testament to",
    "tapestry of",
    "in today's fast-paced world",
    "it is worth noting that",
    "as an ai language model",
    "certainly! here is",
)


def _strip_rtf_to_text(raw: str) -> str:
    """Lightweight read-only RTF control-word stripper for text inspection."""
    text = re.sub(r"\\[a-z]+-?\d*\s?", " ", raw)
    text = re.sub(r"[{}]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _analyze_linguistic_observations(text: str) -> tuple[list[MetricRecord], list[EvidenceRecord], dict[str, Any]]:
    """
    Compute cautious, transparent linguistic indicators.

    CRITICAL REQUIREMENT (§8.B & §8.D):
    - Polished grammar, formal writing, long sentences, or repeated words are NEVER
      proof of AI generation.
    - Weak linguistic heuristics MUST NOT produce an overall document score on their own
      (`contributes_to_score=False` for all linguistic heuristics!).
    """
    cleaned = re.sub(r"\s+", " ", text or "").strip()
    words = re.findall(r"[A-Za-z0-9']+", cleaned)
    sentences = [s.strip() for s in re.split(r"[.!?]+", cleaned) if len(s.strip().split()) >= 3]

    word_count = len(words)
    sent_count = len(sentences)
    metrics: list[MetricRecord] = []
    evidence: list[EvidenceRecord] = []

    if word_count < 30 or sent_count < 3:
        metrics.append(
            MetricRecord(
                metric_name="linguistic_analysis_status",
                metric_category="linguistic",
                correlation_group="observational_linguistic",
                metric_value_num=float(word_count),
                metric_unit="words",
                metric_value_text=f"{word_count} words, {sent_count} sentence(s)",
                indicator_score=None,
                weight=0.0,
                metric_interpretation=(
                    "Too little prose text (<30 words or <3 sentences) for even observational "
                    "linguistic distribution analysis."
                ),
                evidence_description=f"Extracted {word_count} words across {sent_count} sentences.",
                reliability="observational",
                limitations="Short captions, outlines, and sparse slides cannot be linguistically assessed.",
                detector_version="local_linguistic_obs_1.0.0",
                contributes_to_score=False,
            )
        )
        return metrics, evidence, {"word_count": word_count, "sentence_count": sent_count}

    sent_lengths = [len(s.split()) for s in sentences]
    mean_len = float(statistics.mean(sent_lengths))
    std_len = float(statistics.pstdev(sent_lengths)) if len(sent_lengths) > 1 else 0.0
    burstiness_cv = round(std_len / (mean_len + 1e-6), 3)

    lower_words = [w.lower() for w in words]
    ttr = round(len(set(lower_words)) / float(word_count), 3)

    lower_text = cleaned.lower()
    matched_formulaic = [p for p in _FORMULAIC_PHRASES if p in lower_text]

    metrics.append(
        MetricRecord(
            metric_name="linguistic_stylometric_observations",
            metric_category="linguistic",
            correlation_group="observational_linguistic",
            metric_value_num=burstiness_cv,
            metric_unit="sent_len_cv",
            metric_value_text=(
                f"words={word_count}, sentences={sent_count}, "
                f"sentence_length_CV={burstiness_cv:.3f}, lexical_diversity_TTR={ttr:.3f}"
            ),
            indicator_score=None,  # NEVER allowed to drive document score alone!
            weight=0.0,
            metric_interpretation=(
                "Observational stylometric statistics only. Uniform sentence length, polished "
                "grammar, or formal academic prose is NOT evidence of AI generation and does "
                "not contribute to an overall document score."
            ),
            evidence_description=(
                f"Analysed {word_count} words / {sent_count} sentences "
                f"(mean length={mean_len:.1f} words, CV={burstiness_cv:.3f}, TTR={ttr:.3f})."
            ),
            reliability="observational",
            limitations=(
                "Stylometric heuristics have high false-positive rates on non-native English "
                "writers, technical reports, and heavily edited academic documents."
            ),
            detector_version="local_linguistic_obs_1.0.0",
            contributes_to_score=False,
            details={
                "word_count": word_count,
                "sentence_count": sent_count,
                "mean_sentence_length": round(mean_len, 2),
                "sentence_length_cv": burstiness_cv,
                "type_token_ratio": ttr,
                "formulaic_phrase_hits": matched_formulaic,
            },
        )
    )

    if matched_formulaic:
        evidence.append(
            EvidenceRecord(
                evidence_type="linguistic_formulaic_phrases",
                evidence_description=(
                    f"Formulaic/template phrases observed in document text: "
                    f"{', '.join(repr(p) for p in matched_formulaic[:5])}. "
                    "Informational only — does not establish AI authorship."
                ),
                severity="notice",
                file_location="document:text",
                technical_details={"matched_phrases": matched_formulaic},
            )
        )

    return metrics, evidence, {
        "word_count": word_count,
        "sentence_count": sent_count,
        "sentence_length_cv": burstiness_cv,
        "type_token_ratio": ttr,
        "formulaic_phrase_hits": matched_formulaic,
    }


class DocumentAssessmentEngine(BaseAssessmentEngine):
    """
    File-specific Document AI-Generation Assessment Engine.

    Supports PDF, DOCX, ODT, PPTX, RTF, TXT, and reports legacy binary DOC limitations clearly.
    Reports four dimensions separately:
    1. Document structure (pages, paragraphs, headings, tables)
    2. Metadata & provenance (Author, Creator, Producer, timestamps, AI tool markers)
    3. Observational linguistic metrics (explicitly prevented from generating a standalone score)
    4. Embedded raster images sent through ImageAssessmentEngine with parent page/location refs
    """

    engine_name = "document_forensics_engine"
    display_name = "Document Structure, Metadata & Embedded-Media Engine"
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
        return set(SUPPORTED_DOCUMENT_FORMATS)

    def describe(self) -> EngineDescriptor:
        return EngineDescriptor(
            engine_name=self.engine_name,
            display_name=self.display_name,
            engine_version=self.engine_version,
            supported_file_types=sorted(SUPPORTED_DOCUMENT_FORMATS),
            availability="available",
            configuration_status=(
                "Read-only PDF/DOCX/ODT/PPTX/RTF/TXT structure, metadata, observational linguistic, "
                "and embedded-image forensics active (legacy binary .doc limited to metadata/not_assessable)."
            ),
            external_service_used=self.image_engine.describe().external_service_used,
            techniques=[
                "Document structure parsing (pages, paragraphs, headings, tables)",
                "Creation/modification metadata & AI tool provenance scanning",
                "Observational stylometric analysis (never used alone to assign a score)",
                "Embedded raster image extraction with page/location tracking delegated to Image Forensics Engine",
            ],
            known_limitations=[
                "Weak linguistic heuristics NEVER produce an overall numerical document score; text-only documents without explicit AI provenance return insufficient_evidence.",
                "Polished grammar, formal tone, and consistent structure are NOT proof of AI generation.",
                "Legacy binary OLE .doc files cannot be reliably parsed without external conversion and return not_assessable.",
                "Encrypted/password-protected PDFs cannot be extracted.",
            ],
        )

    def _extract_doc_structure_and_text(
        self,
        fmt: str,
        file_path: Path,
        context: AssessmentContext,
    ) -> tuple[dict[str, Any], dict[str, str], str, list[Any]]:
        """Return (structure_summary, metadata_dict, extracted_text, embedded_image_candidates)."""
        structure: dict[str, Any] = {}
        doc_meta: dict[str, str] = {}
        full_text_parts: list[str] = []
        embedded_cands: list[Any] = []

        if fmt == "pdf":
            reader = PdfReader(str(file_path))
            if reader.is_encrypted:
                raise PermissionError("PDF is password-protected/encrypted.")
            page_count = len(reader.pages)
            for idx, page in enumerate(reader.pages[:100], start=1):
                try:
                    txt = page.extract_text() or ""
                    if txt.strip():
                        full_text_parts.append(txt)
                except Exception:
                    continue
            raw_meta = reader.metadata or {}
            for k, v in raw_meta.items():
                if v is not None:
                    doc_meta[str(k).lstrip("/")] = str(v)[:300]
            structure = {"page_count": page_count, "encrypted": False}
            embedded_cands = extract_pdf_images(
                file_path=file_path,
                parent_file_id=context.file_id,
                parent_original_path=context.relative_path,
                parent_final_path=context.relative_path,
                key_prefix=f"s5_{context.file_id}",
                max_images=25,
            )

        elif fmt == "docx":
            with zipfile.ZipFile(file_path, "r") as zf:
                names = set(zf.namelist())
                if "word/document.xml" not in names:
                    raise ValueError("DOCX archive missing word/document.xml.")
                root = ET.fromstring(zf.read("word/document.xml"))
                para_count = 0
                heading_count = 0
                table_count = 0
                for elem in root.iter():
                    tag = elem.tag.split("}")[-1]
                    if tag == "p":
                        para_count += 1
                        p_text = "".join(
                            t.text or "" for t in elem.iter() if t.tag.split("}")[-1] == "t"
                        ).strip()
                        if p_text:
                            full_text_parts.append(p_text)
                    elif tag == "pStyle":
                        val = elem.attrib.get("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}val", "")
                        if "heading" in val.lower() or "title" in val.lower():
                            heading_count += 1
                    elif tag == "tbl":
                        table_count += 1
                structure = {
                    "paragraph_count": para_count,
                    "heading_count": heading_count,
                    "table_count": table_count,
                }
                for prop_file in ("docProps/core.xml", "docProps/app.xml"):
                    if prop_file in names:
                        try:
                            proot = ET.fromstring(zf.read(prop_file))
                            for child in proot:
                                key = child.tag.split("}")[-1]
                                if child.text and child.text.strip():
                                    doc_meta[key] = child.text.strip()[:300]
                        except Exception:
                            pass
            embedded_cands = extract_docx_images(
                file_path=file_path,
                parent_file_id=context.file_id,
                parent_original_path=context.relative_path,
                parent_final_path=context.relative_path,
                key_prefix=f"s5_{context.file_id}",
                max_images=25,
            )

        elif fmt == "odt":
            with zipfile.ZipFile(file_path, "r") as zf:
                names = set(zf.namelist())
                if "content.xml" not in names:
                    raise ValueError("ODT archive missing content.xml.")
                root = ET.fromstring(zf.read("content.xml"))
                para_count = 0
                heading_count = 0
                table_count = 0
                for elem in root.iter():
                    tag = elem.tag.split("}")[-1]
                    if tag == "p":
                        para_count += 1
                        txt = "".join(elem.itertext()).strip()
                        if txt:
                            full_text_parts.append(txt)
                    elif tag == "h":
                        heading_count += 1
                        txt = "".join(elem.itertext()).strip()
                        if txt:
                            full_text_parts.append(txt)
                    elif tag == "table":
                        table_count += 1
                structure = {
                    "paragraph_count": para_count,
                    "heading_count": heading_count,
                    "table_count": table_count,
                }
                if "meta.xml" in names:
                    try:
                        mroot = ET.fromstring(zf.read("meta.xml"))
                        for elem in mroot.iter():
                            key = elem.tag.split("}")[-1]
                            if key in ("generator", "creator", "initial-creator", "creation-date", "date", "editing-cycles") and elem.text:
                                doc_meta[key] = elem.text.strip()[:300]
                    except Exception:
                        pass
            embedded_cands = extract_odt_images(
                file_path=file_path,
                parent_file_id=context.file_id,
                parent_original_path=context.relative_path,
                parent_final_path=context.relative_path,
                key_prefix=f"s5_{context.file_id}",
                max_images=25,
            )

        elif fmt == "pptx":
            with zipfile.ZipFile(file_path, "r") as zf:
                slide_files = sorted(
                    n for n in zf.namelist() if n.startswith("ppt/slides/slide") and n.endswith(".xml")
                )
                for sf in slide_files:
                    try:
                        sroot = ET.fromstring(zf.read(sf))
                        txt = " ".join(t.text.strip() for t in sroot.iter() if t.tag.split("}")[-1] == "t" and t.text)
                        if txt.strip():
                            full_text_parts.append(txt.strip())
                    except Exception:
                        continue
                structure = {"slide_count": len(slide_files)}
            embedded_cands = extract_pptx_images(
                file_path=file_path,
                parent_file_id=context.file_id,
                parent_original_path=context.relative_path,
                parent_final_path=context.relative_path,
                key_prefix=f"s5_{context.file_id}",
                max_images=25,
            )

        elif fmt == "rtf":
            raw = file_path.read_text(encoding="latin-1", errors="replace")[: 5 * 1024 * 1024]
            if not raw.lstrip().startswith("{\\rtf"):
                raise ValueError("Invalid RTF header.")
            cleaned = _strip_rtf_to_text(raw)
            full_text_parts.append(cleaned)
            structure = {"paragraph_count": max(1, raw.count("\\par"))}

        elif fmt == "txt":
            raw = file_path.read_text(encoding="utf-8", errors="replace")[: 5 * 1024 * 1024]
            paras = [p.strip() for p in re.split(r"\n\s*\n", raw) if p.strip()]
            full_text_parts.append(raw)
            structure = {"paragraph_count": len(paras), "line_count": len(raw.splitlines())}

        return structure, doc_meta, "\n".join(full_text_parts), embedded_cands

    def assess(self, context: AssessmentContext) -> FileAssessmentResult:
        started = utc_now()
        fmt = (context.detected_format or "document").lower()

        if fmt == "doc":
            return FileAssessmentResult(
                file_id=context.file_id,
                filename=context.filename,
                relative_path=context.relative_path,
                file_type="doc",
                file_category="document",
                engine_used=self.engine_name,
                engine_version=self.engine_version,
                assessment_status=AssessmentStatus.NOT_ASSESSABLE,
                evidence_sufficiency=AssessmentStatus.NOT_ASSESSABLE,
                sufficiency_reason=(
                    "Legacy binary OLE .doc format cannot be reliably parsed read-only without "
                    "external office conversion; convert to PDF/DOCX first."
                ),
                summary_message=NOT_ASSESSABLE_MESSAGE,
                limitations=["Binary .doc extraction is unsupported in read-only Stage 5 inspection."],
                started_at=started,
                completed_at=utc_now(),
            )

        if context.is_corrupted or not context.file_path.is_file():
            return FileAssessmentResult(
                file_id=context.file_id,
                filename=context.filename,
                relative_path=context.relative_path,
                file_type=fmt,
                file_category="document",
                engine_used=self.engine_name,
                engine_version=self.engine_version,
                assessment_status=AssessmentStatus.ASSESSMENT_FAILED,
                evidence_sufficiency=AssessmentStatus.ASSESSMENT_FAILED,
                sufficiency_reason="Document file is corrupted or missing.",
                summary_message="Assessment failed: unable to read document.",
                error_message=context.corrupted_reason or "Corrupted or missing document.",
                limitations=["A failed assessment is NOT a negative AI-generation result."],
                started_at=started,
                completed_at=utc_now(),
            )

        try:
            structure, doc_meta, full_text, embedded_cands = self._extract_doc_structure_and_text(
                fmt, context.file_path, context
            )
        except PermissionError as exc:
            return FileAssessmentResult(
                file_id=context.file_id,
                filename=context.filename,
                relative_path=context.relative_path,
                file_type=fmt,
                file_category="document",
                engine_used=self.engine_name,
                engine_version=self.engine_version,
                assessment_status=AssessmentStatus.NOT_ASSESSABLE,
                evidence_sufficiency=AssessmentStatus.NOT_ASSESSABLE,
                sufficiency_reason=str(exc),
                summary_message=NOT_ASSESSABLE_MESSAGE,
                limitations=[str(exc)],
                started_at=started,
                completed_at=utc_now(),
            )
        except Exception as exc:
            return FileAssessmentResult(
                file_id=context.file_id,
                filename=context.filename,
                relative_path=context.relative_path,
                file_type=fmt,
                file_category="document",
                engine_used=self.engine_name,
                engine_version=self.engine_version,
                assessment_status=AssessmentStatus.ASSESSMENT_FAILED,
                evidence_sufficiency=AssessmentStatus.ASSESSMENT_FAILED,
                sufficiency_reason=f"Document parsing failed: {exc}",
                summary_message="Assessment failed: corrupted or malformed document.",
                error_message=f"{exc.__class__.__name__}: {exc}",
                limitations=["A failed assessment is NOT a negative AI-generation result."],
                started_at=started,
                completed_at=utc_now(),
            )

        metrics: list[MetricRecord] = []
        evidence: list[EvidenceRecord] = []
        techniques: list[str] = [
            f"Read-only {fmt.upper()} Structure & Metadata Inspection",
            "Observational Linguistic Distribution Analysis",
        ]
        limitations: list[str] = [
            "Linguistic heuristics alone NEVER generate an overall document score; polished writing is not evidence of AI generation.",
            "Missing document metadata is common after PDF/text exports and is never treated as an AI indicator.",
        ]
        detectors: list[DetectorInfo] = [
            DetectorInfo(
                detector_name="local_document_inspector",
                model_version=self.engine_version,
                architecture="Read-only document structure/metadata parser + observational stylometrics + ImageAssessmentEngine for embedded images",
                intended_use="Document provenance, structure, and embedded-image forensic triage",
                supported_formats=sorted(SUPPORTED_DOCUMENT_FORMATS),
                deployment_mode="local_forensic",
                is_calibrated_probability=False,
                configured=True,
                interpretation="Inspected document structure, metadata, text, and any embedded images separately.",
                known_limitations=list(limitations),
            )
        ]

        # 1. Structure metric (observational)
        struct_desc = ", ".join(f"{k}={v}" for k, v in structure.items()) or "basic text"
        metrics.append(
            MetricRecord(
                metric_name="document_structure_summary",
                metric_category="document_structure",
                correlation_group="observational_document",
                metric_value_text=struct_desc,
                indicator_score=None,
                weight=0.0,
                metric_interpretation="Observable document layout and hierarchy (informational only).",
                evidence_description=f"{fmt.upper()} structure: {struct_desc}.",
                reliability="observational",
                limitations="Document formatting is strictly structural context.",
                detector_version="local_document_inspector_1.0.0",
                contributes_to_score=False,
                details=structure,
            )
        )

        # 2. Metadata & Provenance
        ai_meta_hits: list[str] = []
        for mk, mv in doc_meta.items():
            for hit in detect_ai_markers_in_text(mv, source_label=f"Document metadata '{mk}'"):
                if hit not in ai_meta_hits:
                    ai_meta_hits.append(hit)

        has_direct_ai_prov = bool(ai_meta_hits)
        if has_direct_ai_prov:
            metrics.append(
                MetricRecord(
                    metric_name="document_ai_provenance_metadata",
                    metric_category="metadata_provenance",
                    correlation_group="ai_provenance_metadata",
                    metric_value_text="; ".join(ai_meta_hits[:4]),
                    indicator_score=80.0,
                    weight=2.0,
                    metric_interpretation=(
                        "Document metadata references a known generative-AI tool (requires human review)."
                    ),
                    evidence_description="; ".join(ai_meta_hits[:4]),
                    reliability="high",
                    limitations="Document metadata fields can be edited or left over from templates.",
                    detector_version="local_document_inspector_1.0.0",
                    contributes_to_score=True,
                    details={"metadata": doc_meta, "ai_hits": ai_meta_hits},
                )
            )
            for hit in ai_meta_hits:
                evidence.append(
                    EvidenceRecord(
                        evidence_type="document_ai_metadata",
                        evidence_description=hit,
                        severity="high_indicator",
                        file_location="document:metadata",
                        supporting_metadata=doc_meta,
                    )
                )
        else:
            metrics.append(
                MetricRecord(
                    metric_name="document_metadata_summary",
                    metric_category="metadata_provenance",
                    correlation_group="observational_metadata",
                    metric_value_text=(
                        f"{len(doc_meta)} metadata field(s) present"
                        if doc_meta
                        else "No document metadata present (normal; not an AI indicator)"
                    ),
                    indicator_score=None,
                    weight=0.0,
                    metric_interpretation=(
                        "No generative-AI tool metadata detected. Missing metadata is NOT evidence of AI generation."
                    ),
                    evidence_description=", ".join(f"{k}={v[:60]}" for k, v in list(doc_meta.items())[:6])
                    or "No metadata fields found.",
                    reliability="observational",
                    limitations="Metadata is easily stripped during PDF printing or document export.",
                    detector_version="local_document_inspector_1.0.0",
                    contributes_to_score=False,
                    details={"metadata": doc_meta},
                )
            )

        # 3. Observational linguistic findings (NEVER contributes to overall score!)
        ling_metrics, ling_evidence, ling_summary = _analyze_linguistic_observations(full_text)
        metrics.extend(ling_metrics)
        evidence.extend(ling_evidence)

        # 4. Embedded image extraction & assessment (preserving page/location references!)
        assessable_imgs = [
            c for c in embedded_cands if getattr(c, "assessable", False) and getattr(c, "raw_bytes", None)
        ]
        embedded_img_results: list[dict[str, Any]] = []
        embedded_scores: list[float] = []
        if assessable_imgs:
            techniques.append("Embedded Document Image Forensics (via Image Assessment Engine)")
            context.temp_dir.mkdir(parents=True, exist_ok=True)
            work_dir = Path(tempfile.mkdtemp(prefix="stage5_doc_img_", dir=str(context.temp_dir)))
            try:
                for idx, cand in enumerate(assessable_imgs[:15], start=1):
                    ext = ".png" if (cand.image_format or "png") != "jpeg" else ".jpg"
                    ip = work_dir / f"doc_img_{idx:02d}{ext}"
                    ip.write_bytes(cand.raw_bytes)
                    page_num = (cand.metadata or {}).get("page_number")
                    img_res = self.image_engine.assess_image_path(
                        file_path=ip,
                        file_id=context.file_id,
                        filename=f"{context.filename}::{cand.image_location}",
                        relative_path=f"{context.relative_path}::{cand.image_location}",
                        detected_format=cand.image_format or "png",
                        file_location=cand.image_location or f"embedded_image_{idx}",
                    )
                    if img_res.score_type == "direct_provenance_composite_indicator":
                        has_direct_ai_prov = True
                    embedded_img_results.append(
                        {
                            "location": cand.image_location,
                            "page": page_num,
                            "status": img_res.assessment_status.value,
                            "overall_score": img_res.overall_score,
                            "classification": img_res.classification.value if img_res.classification else None,
                            "red_flag": img_res.red_flag,
                            "summary": img_res.summary_message,
                        }
                    )
                    if img_res.assessment_status == AssessmentStatus.ASSESSED and img_res.overall_score is not None:
                        embedded_scores.append(img_res.overall_score)
                        evidence.append(
                            EvidenceRecord(
                                evidence_type=(
                                    "document_embedded_image_high_indicator"
                                    if img_res.red_flag
                                    else "document_embedded_image_assessed"
                                ),
                                evidence_description=(
                                    f"Embedded image at {cand.image_location} scored "
                                    f"{img_res.overall_score:.1f}% in image forensics."
                                ),
                                severity="high_indicator" if img_res.red_flag else "info",
                                file_location=cand.image_location,
                                document_page=int(page_num) if isinstance(page_num, int) else None,
                                technical_details={
                                    "image_score": img_res.overall_score,
                                    "red_flag": img_res.red_flag,
                                },
                            )
                        )
            finally:
                shutil.rmtree(work_dir, ignore_errors=True)

        if embedded_scores:
            mean_emb = round(sum(embedded_scores) / len(embedded_scores), 2)
            max_emb = round(max(embedded_scores), 2)
            metrics.append(
                MetricRecord(
                    metric_name="document_embedded_images_forensics",
                    metric_category="embedded_images",
                    correlation_group="document_embedded_images",
                    metric_value_num=mean_emb,
                    metric_unit="%",
                    indicator_score=max_emb if any(s > self.settings.ai_assessment_red_flag_threshold for s in embedded_scores) else mean_emb,
                    weight=1.4,
                    metric_interpretation=(
                        f"Assessed {len(embedded_scores)} embedded image(s) "
                        f"(mean={mean_emb:.1f}%, max={max_emb:.1f}%). Embedded image indicators "
                        "reflect visual assets inside the document, not necessarily its prose text."
                    ),
                    evidence_description=(
                        f"{len(embedded_scores)} embedded image(s) extracted and assessed with page/location links."
                    ),
                    reliability="medium",
                    limitations=(
                        "Embedded images in PDFs/DOCX are often re-encoded or compressed by document "
                        "exporters; image indicators do not establish AI-generated document prose."
                    ),
                    detector_version=f"{self.image_engine.engine_name}:{self.image_engine.engine_version}",
                    contributes_to_score=True,
                    details={"embedded_images": embedded_img_results},
                )
            )

        agg = aggregate_metrics(
            metrics,
            red_flag_threshold=self.settings.ai_assessment_red_flag_threshold,
            has_direct_ai_provenance=has_direct_ai_prov,
        )

        # Document score requires embedded images OR direct AI provenance — NEVER linguistic heuristics alone!
        sufficiency = evaluate_evidence_sufficiency(
            metrics=metrics,
            aggregation=agg,
            min_independent_groups=1,
            allow_single_high_reliability=True,
            domain_note=(
                "Document contains no assessable embedded images or explicit AI provenance metadata; "
                "weak linguistic heuristics alone do not support an overall document AI score."
            ),
        )

        separate_findings = {
            "structural_findings": structure,
            "metadata_findings": doc_meta,
            "linguistic_findings": ling_summary,
            "embedded_image_findings": embedded_img_results,
        }

        if not sufficiency.allow_score:
            return FileAssessmentResult(
                file_id=context.file_id,
                filename=context.filename,
                relative_path=context.relative_path,
                file_type=fmt,
                file_category="document",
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
                    "Document structure, metadata, and linguistic observations recorded; "
                    "insufficient defensible evidence to assign an overall AI-generation score."
                ),
                metadata=separate_findings,
                started_at=started,
                completed_at=utc_now(),
            )

        summary_msg = (
            f"Document indicator score {agg.overall_score:.1f}% "
            f"({agg.classification.value if agg.classification else 'unclassified'}) "
            "based on embedded-image forensics and/or explicit provenance metadata."
        )
        if agg.red_flag and agg.red_flag_warning:
            summary_msg = f"{agg.red_flag_warning} ({summary_msg})"

        return FileAssessmentResult(
            file_id=context.file_id,
            filename=context.filename,
            relative_path=context.relative_path,
            file_type=fmt,
            file_category="document",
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
                **separate_findings,
                "scoring_groups": summarize_scoring_groups(agg),
                "scoring_notes": agg.scoring_notes,
            },
            started_at=started,
            completed_at=utc_now(),
        )
