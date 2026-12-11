import type { FileOperationRecord, ProcessingEventRecord } from './submission';

export interface AIAssessmentMetricRecord {
  id: string;
  metric_name: string;
  metric_category: string;
  correlation_group: string;
  metric_value_num: number | null;
  metric_value_text: string | null;
  metric_unit: string | null;
  indicator_score: number | null;
  weight: number;
  metric_interpretation: string;
  evidence_description: string;
  reliability: string;
  limitations: string;
  detector_version: string | null;
  contributes_to_score: boolean;
  details_json: Record<string, unknown>;
  created_at: string;
}

export interface AIAssessmentEvidenceRecord {
  id: string;
  evidence_type: string;
  evidence_description: string;
  severity: string;
  file_location: string | null;
  video_timestamp_seconds: number | null;
  document_page: number | null;
  supporting_metadata_json: Record<string, unknown>;
  technical_details_json: Record<string, unknown>;
  created_at: string;
}

export interface DetectorInfoRecord {
  detector_name: string;
  model_version: string;
  architecture: string;
  intended_use: string;
  supported_formats: string[];
  deployment_mode: string;
  is_calibrated_probability: boolean;
  configured: boolean;
  raw_output?: Record<string, unknown>;
  interpretation?: string;
  known_limitations?: string[];
}

export interface AIAssessmentFileSummaryRecord {
  id: string;
  stage5_run_id: string;
  submission_id: string;
  file_id: string;
  filename: string;
  relative_path: string;
  file_type: string;
  file_category: string;
  assessment_status: string;
  engine_used: string;
  engine_version: string;
  overall_score: number | null;
  score_type: string | null;
  is_calibrated_probability: boolean;
  classification: string | null;
  red_flag: boolean;
  red_flag_warning: string | null;
  evidence_sufficiency: string;
  sufficiency_reason: string;
  techniques_used: string[];
  detector_info: DetectorInfoRecord[];
  limitations: string[];
  summary_message: string;
  error_message: string | null;
  metrics_count: number;
  evidence_count: number;
  started_at: string | null;
  completed_at: string | null;
}

export interface Stage5FileDetailResponse {
  submission_id: string;
  file_assessment: AIAssessmentFileSummaryRecord;
  metrics: AIAssessmentMetricRecord[];
  evidence: AIAssessmentEvidenceRecord[];
  metadata: Record<string, unknown>;
  stage5_operations: FileOperationRecord[];
}

export interface Stage5RunRecord {
  id: string;
  submission_id: string;
  stage2_run_id: string | null;
  run_number: number;
  status: string;
  current_operation: string | null;
  job_id: string | null;
  total_files: number;
  processed_files: number;
  assessed_files: number;
  insufficient_evidence_files: number;
  not_assessable_files: number;
  failed_files: number;
  red_flag_files: number;
  elevated_files: number;
  external_detectors_enabled: boolean;
  red_flag_threshold: number;
  detector_summary: Record<string, unknown>;
  report_available: boolean;
  error_message: string | null;
  started_at: string | null;
  completed_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface Stage5CountsRecord {
  total_files: number;
  processed_files: number;
  assessed_files: number;
  insufficient_evidence_files: number;
  not_assessable_files: number;
  failed_files: number;
  red_flag_files: number;
  elevated_files: number;
}

export interface Stage5SummaryResponse {
  submission_id: string;
  competition_id: string;
  stage5_status: string;
  run: Stage5RunRecord | null;
  counts: Stage5CountsRecord;
  red_flag_threshold: number;
  red_flag_warning_text: string;
  human_review_disclaimer: string;
  report_ready: boolean;
  report_download_url: string | null;
  events: ProcessingEventRecord[];
}

export interface Stage5ProgressResponse {
  submission_id: string;
  stage5_run_id: string | null;
  status: string;
  current_operation: string | null;
  percentage_completion: number;
  steps: Record<string, string>;
  total_files: number;
  processed_files: number;
  assessed_files: number;
  insufficient_evidence_files: number;
  not_assessable_files: number;
  failed_files: number;
  red_flag_files: number;
  error_message: string | null;
  updated_at: string;
}

export interface Stage5FilesListResponse {
  submission_id: string;
  stage5_run_id: string;
  total: number;
  page: number;
  page_size: number;
  red_flag_threshold: number;
  items: AIAssessmentFileSummaryRecord[];
}

export interface Stage5EngineDescriptor {
  engine_name: string;
  display_name: string;
  engine_version: string;
  supported_file_types: string[];
  availability: string;
  configuration_status: string;
  external_service_used: boolean;
  techniques: string[];
  known_limitations: string[];
}
