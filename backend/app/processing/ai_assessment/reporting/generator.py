from datetime import datetime, timezone
from typing import Any

from app.models.stage5 import (
    AIAssessmentEvidence,
    AIAssessmentMetric,
    AIAssessmentRun,
    AssessmentStatus,
    Stage5Run,
)
from app.models.submission import Submission
from app.processing.ai_assessment.models import (
    HUMAN_REVIEW_DISCLAIMER,
    NOT_ASSESSABLE_MESSAGE,
    RED_FLAG_WARNING,
)

STAGE5_REPORT_FILENAME = "stage5_ai_assessment_report.json"


def build_stage5_report(
    *,
    submission: Submission,
    stage5_run: Stage5Run,
    file_runs: list[AIAssessmentRun],
    metrics_by_run_id: dict[str, list[AIAssessmentMetric]],
    evidence_by_run_id: dict[str, list[AIAssessmentEvidence]],
    engine_descriptors: list[dict[str, Any]],
) -> dict[str, Any]:
    """
    Build the comprehensive 12-section Stage 5 Final AI-Generation Assessment Report
    (saved separately from Stage 1 and Stage 2 manifests so earlier reports are never overwritten).
    """
    per_file_results: list[dict[str, Any]] = []
    high_risk_files: list[dict[str, Any]] = []
    unsupported_files: list[dict[str, Any]] = []
    failed_assessments: list[dict[str, Any]] = []
    all_detectors_seen: dict[str, dict[str, Any]] = {}
    all_limitations: list[str] = [
        "Composite heuristic scores are NOT statistically calibrated probabilities and NEVER constitute proof of AI generation.",
        "Missing metadata, polished prose, clean code, high polygon counts, Blender modifiers, or flattened PSD layers are never proof of AI generation.",
        "Red flags (>70% strictly; 70.0% is Elevated, not Red Flag) indicate submissions requiring prioritized human review.",
    ]

    for fr in file_runs:
        f_metrics = metrics_by_run_id.get(fr.id, [])
        f_evidence = evidence_by_run_id.get(fr.id, [])

        for det in fr.detector_info_json or []:
            key = f"{det.get('detector_name')}:{det.get('model_version')}"
            if key not in all_detectors_seen:
                all_detectors_seen[key] = det

        metrics_payload = [
            {
                "metric_name": m.metric_name,
                "metric_category": m.metric_category,
                "correlation_group": m.correlation_group,
                "metric_value_num": m.metric_value_num,
                "metric_value_text": m.metric_value_text,
                "metric_unit": m.metric_unit,
                "indicator_score": m.indicator_score,
                "weight": m.weight,
                "interpretation": m.metric_interpretation,
                "evidence_description": m.evidence_description,
                "reliability": m.reliability,
                "limitations": m.limitations,
                "detector_version": m.detector_version,
                "contributes_to_score": m.contributes_to_score,
            }
            for m in f_metrics
        ]
        evidence_payload = [
            {
                "evidence_type": e.evidence_type,
                "evidence_description": e.evidence_description,
                "severity": e.severity,
                "file_location": e.file_location,
                "video_timestamp_seconds": e.video_timestamp_seconds,
                "document_page": e.document_page,
                "supporting_metadata": e.supporting_metadata_json or {},
                "technical_details": e.technical_details_json or {},
            }
            for e in f_evidence
        ]

        entry = {
            "assessment_run_id": fr.id,
            "file_id": fr.file_id,
            "filename": fr.filename,
            "relative_path": fr.relative_path,
            "file_type": fr.file_type,
            "file_category": fr.file_category,
            "assessment_status": fr.assessment_status,
            "evidence_sufficiency": fr.evidence_sufficiency,
            "sufficiency_reason": fr.sufficiency_reason,
            "engine_used": fr.engine_used,
            "engine_version": fr.engine_version,
            "overall_score": fr.overall_score,
            "score_type": fr.score_type,
            "is_calibrated_probability": fr.is_calibrated_probability,
            "classification": fr.classification,
            "red_flag": fr.red_flag,
            "red_flag_warning": fr.red_flag_warning,
            "techniques_used": fr.techniques_used_json or [],
            "detector_info": fr.detector_info_json or [],
            "summary_message": fr.summary_message,
            "limitations": fr.limitations_json or [],
            "error_message": fr.error_message,
            "metrics_count": len(metrics_payload),
            "evidence_count": len(evidence_payload),
            "metrics": metrics_payload,
            "evidence": evidence_payload,
            "started_at": fr.started_at.isoformat() if fr.started_at else None,
            "completed_at": fr.completed_at.isoformat() if fr.completed_at else None,
        }
        per_file_results.append(entry)

        if fr.red_flag:
            high_risk_files.append(
                {
                    "file_id": fr.file_id,
                    "filename": fr.filename,
                    "relative_path": fr.relative_path,
                    "file_type": fr.file_type,
                    "overall_score": fr.overall_score,
                    "score_type": fr.score_type,
                    "classification": fr.classification,
                    "red_flag_warning": fr.red_flag_warning or RED_FLAG_WARNING,
                    "engine_used": fr.engine_used,
                    "key_evidence": [e["evidence_description"] for e in evidence_payload[:5]],
                }
            )

        if fr.assessment_status == AssessmentStatus.NOT_ASSESSABLE.value:
            unsupported_files.append(
                {
                    "file_id": fr.file_id,
                    "filename": fr.filename,
                    "file_type": fr.file_type,
                    "message": NOT_ASSESSABLE_MESSAGE,
                    "reason": fr.sufficiency_reason,
                    "limitations": fr.limitations_json or [],
                }
            )

        if fr.assessment_status == AssessmentStatus.ASSESSMENT_FAILED.value:
            failed_assessments.append(
                {
                    "file_id": fr.file_id,
                    "filename": fr.filename,
                    "file_type": fr.file_type,
                    "error_message": fr.error_message,
                    "note": "A failed assessment is NOT a negative AI-generation result.",
                }
            )

    return {
        "report_version": "5.0",
        "stage": "stage5_multimodal_ai_assessment",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        # 1. Submission information
        "submission": {
            "submission_id": submission.id,
            "competition_id": submission.competition_id,
            "competition_name": submission.competition_name,
            "original_filename": submission.original_filename,
            "upload_mode": submission.upload_mode,
            "uploaded_at": submission.uploaded_at.isoformat() if submission.uploaded_at else None,
        },
        # 2. Assessment date and time
        "assessment_timing": {
            "stage5_run_id": stage5_run.id,
            "run_number": stage5_run.run_number,
            "status": stage5_run.status,
            "started_at": stage5_run.started_at.isoformat() if stage5_run.started_at else None,
            "completed_at": stage5_run.completed_at.isoformat() if stage5_run.completed_at else None,
        },
        # 3. Overall assessment summary
        "overall_summary": {
            "total_files": stage5_run.total_files,
            "assessed_files": stage5_run.assessed_files,
            "insufficient_evidence_files": stage5_run.insufficient_evidence_files,
            "not_assessable_files": stage5_run.not_assessable_files,
            "failed_files": stage5_run.failed_files,
            "elevated_indication_files": stage5_run.elevated_files,
            "red_flag_files": stage5_run.red_flag_files,
            "red_flag_threshold_exclusive": stage5_run.red_flag_threshold,
            "external_detectors_enabled": stage5_run.external_detectors_enabled,
            "reporting_bands": {
                "0_to_30": "low_indication (Neutral)",
                "above_30_to_50": "limited_indication (Neutral)",
                "above_50_to_70": "elevated_indication (Warning; 70.0% does NOT trigger red flag)",
                "above_70_to_100": "high_indication (Red flag)",
            },
        },
        # 4. Per-file assessment results (including 6. evidence & 7. technical metrics)
        "per_file_results": per_file_results,
        # 5. High-risk files (>70% red flags)
        "high_risk_files": high_risk_files,
        # 8. Detector/model & engine information
        "detectors_and_engines": {
            "detectors_used": list(all_detectors_seen.values()),
            "registered_engines": engine_descriptors,
            "external_detectors_enabled": stage5_run.external_detectors_enabled,
        },
        # 9. Unsupported file types
        "unsupported_files": unsupported_files,
        # 10. Failed assessments
        "failed_assessments": failed_assessments,
        # 11. Methodological limitations
        "methodological_limitations": all_limitations,
        # 12. Human-review disclaimer
        "human_review_disclaimer": HUMAN_REVIEW_DISCLAIMER,
    }
