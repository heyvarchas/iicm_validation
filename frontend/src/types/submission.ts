export type SubmissionLifecycleStatus =
  | 'uploading'
  | 'queued'
  | 'extracting'
  | 'inspecting'
  | 'converting'
  | 'validating'
  | 'completed'
  | 'completed_with_warnings'
  | 'failed';

export type FileProcessingOutcome =
  | 'EXPLICITLY_PERMITTED'
  | 'EXPLICITLY_PROHIBITED'
  | 'UNSPECIFIED'
  | 'ACTUAL_FORMAT_MISMATCH'
  | 'CONVERSION_REQUIRED'
  | 'CONVERSION_SUCCESSFUL'
  | 'CONVERSION_FAILED'
  | 'MANUAL_REVIEW_REQUIRED'
  | 'UNCHANGED';

export interface SubmissionRecord {
  id: string;
  competition_id: string;
  competition_name: string;
  original_filename: string;
  upload_mode: 'zip' | 'files' | 'folder' | string;
  status: SubmissionLifecycleStatus;
  current_stage: string;
  current_operation: string | null;
  job_id: string | null;
  total_files: number;
  processed_files: number;
  compliant_files: number;
  converted_files: number;
  failed_conversions: number;
  manual_review_files: number;
  unspecified_files: number;
  ignored_os_files: number;
  total_size_bytes: number;
  original_storage_path: string;
  processed_storage_path: string;
  error_message: string | null;
  metadata_json: Record<string, unknown>;
  uploaded_at: string;
  started_at: string | null;
  completed_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface SubmissionCreateResponse {
  submission: SubmissionRecord;
  job_id: string | null;
  message: string;
}

export interface SubmissionListResponse {
  total: number;
  submissions: SubmissionRecord[];
}

export interface SubmissionProgressResponse {
  submission_id: string;
  competition_id: string;
  status: SubmissionLifecycleStatus;
  current_stage: string;
  current_operation: string | null;
  job_id: string | null;
  total_files: number;
  processed_files: number;
  compliant_files: number;
  successful_conversions: number;
  failed_conversions: number;
  manual_review_files: number;
  unspecified_files: number;
  ignored_os_files: number;
  percentage_completion: number;
  error_message: string | null;
  stages: {
    extraction?: string;
    inventory?: string;
    inspection?: string;
    conversion?: string;
    validation?: string;
    [key: string]: string | undefined;
  };
  updated_at: string;
}

export interface SubmissionFileRecord {
  id: string;
  submission_id: string;
  original_path: string;
  original_filename: string;
  original_extension: string;
  detected_format: string;
  detected_extension: string | null;
  mime_type: string;
  magic_description: string | null;
  file_category: string;
  detection_status: string;
  size_bytes: number;
  sha256: string;
  deliverable_category: string;
  deliverable_name: string | null;
  deliverable_confidence: string;
  required_format: string | null;
  rule_policy_status: string;
  processing_status: FileProcessingOutcome | string;
  outcome_tags: string[];
  action_taken: string;
  reason: string;
  processed_path: string | null;
  processed_filename: string | null;
  processed_format: string | null;
  processed_size_bytes: number | null;
  processed_sha256: string | null;
  included_in_download: boolean;
  metadata_json: Record<string, unknown>;
  created_at: string;
  updated_at: string;
}

export interface FileOperationRecord {
  id: string;
  submission_id: string;
  file_id: string | null;
  stage: string;
  operation_type: string;
  original_filename: string;
  resulting_filename: string | null;
  source_format: string | null;
  target_format: string | null;
  source_sha256: string | null;
  resulting_sha256: string | null;
  success: boolean;
  explanation: string;
  details_json: Record<string, unknown>;
  created_at: string;
}

export interface ProcessingEventRecord {
  id: string;
  submission_id: string;
  stage: string;
  event_type: string;
  level: string;
  message: string;
  details_json: Record<string, unknown>;
  created_at: string;
}

export interface Stage1Counts {
  total_files_inspected: number;
  compliant_files: number;
  converted_files: number;
  failed_conversions: number;
  unspecified_files: number;
  manual_review_files: number;
  mismatch_files: number;
  prohibited_files: number;
  corrupted_files: number;
  ignored_os_files: number;
  included_in_download: number;
}

export interface Stage1SummaryResponse {
  submission: SubmissionRecord;
  counts: Stage1Counts;
  outcome_breakdown: Record<string, number>;
  download_ready: boolean;
  stage2_status: string;
  stage3_status: string;
  files: SubmissionFileRecord[];
  events: ProcessingEventRecord[];
}

export interface SubmissionFileDetailResponse {
  file: SubmissionFileRecord;
  operations: FileOperationRecord[];
}

export interface SelectedUploadItem {
  file: File;
  relativePath: string;
}
