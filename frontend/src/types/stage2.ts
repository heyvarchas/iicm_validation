import type { FileOperationRecord, ProcessingEventRecord } from './submission';

export type Stage2LifecycleStatus =
  | 'pending'
  | 'queued'
  | 'renaming'
  | 'extracting_images'
  | 'searching_sources'
  | 'packaging'
  | 'completed'
  | 'completed_with_warnings'
  | 'failed'
  | 'skipped';

export interface Stage2NamingCounts {
  total_files_inspected: number;
  already_compliant_files: number;
  renamed_files: number;
  failed_renames: number;
  collision_count: number;
  skipped_files: number;
}

export interface Stage2ImageDiscoveryCounts {
  total_images_discovered: number;
  assessable_images: number;
  unique_images_count: number;
  duplicate_images_count: number;
  near_duplicate_images_count: number;
  filtered_out_images_count: number;
  images_not_assessable: number;
  images_analysed: number;
  images_with_high_confidence_match: number;
  images_no_reliable_match: number;
  provider_error_count: number;
}

export interface Stage2RunRecord {
  id: string;
  submission_id: string;
  run_number: number;
  status: Stage2LifecycleStatus | string;
  current_operation: string | null;
  job_id: string | null;
  competition_id: string;
  event_code: string;
  iit_code: string;
  is_temporary_iit_code: boolean;
  iit_code_source: string;
  iit_code_note: string | null;
  search_provider: string;
  provider_configured: boolean;
  provider_status_message: string | null;
  stage2_storage_path: string | null;
  manifest_path: string | null;
  error_message: string | null;
  metadata_json: Record<string, unknown>;
  started_at: string | null;
  completed_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface FileRenameOperationRecord {
  id: string;
  submission_id: string;
  stage2_run_id: string;
  file_id: string;
  competition_id: string;
  event_code: string;
  iit_code: string;
  is_temporary_iit_code: boolean;
  original_path: string;
  original_filename: string;
  stage1_path: string | null;
  stage1_filename: string | null;
  expected_prefix: string;
  final_path: string | null;
  final_filename: string | null;
  compliance_issue: string;
  was_already_compliant: boolean;
  rename_occurred: boolean;
  collision_detected: boolean;
  collision_resolution: string | null;
  status: string;
  reason: string;
  error_message: string | null;
  source_sha256: string | null;
  final_sha256: string | null;
  included_in_download: boolean;
  details_json: Record<string, unknown>;
  created_at: string;
}

export interface ImageSourceCandidateRecord {
  id: string;
  search_job_id: string;
  extracted_image_id: string;
  rank: number;
  is_primary_result: boolean;
  source_page_url: string;
  matched_image_url: string | null;
  page_title: string | null;
  domain: string | null;
  match_type: string;
  raw_provider_score: number | null;
  similarity_score: number;
  score_explanation: string;
  confidence_classification: string;
  meets_threshold: boolean;
  url_validated: boolean;
  url_validation_note: string | null;
  evidence_json: Record<string, unknown>;
  created_at: string;
}

export interface ImageSourceSearchJobRecord {
  id: string;
  submission_id: string;
  stage2_run_id: string;
  extracted_image_id: string;
  parent_file_id: string;
  search_provider: string;
  search_status: string;
  confidence_threshold: number;
  total_candidates_returned: number;
  high_confidence_match_count: number;
  top_match_classification: string;
  meets_threshold: boolean;
  summary_message: string;
  error_code: string | null;
  error_details: string | null;
  reused_from_job_id: string | null;
  raw_evidence_json: Record<string, unknown>;
  searched_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface ExtractedImageWithDiscoveryRecord {
  id: string;
  submission_id: string;
  stage2_run_id: string;
  parent_file_id: string;
  parent_original_path: string;
  parent_final_path: string | null;
  image_location: string | null;
  extraction_method: string;
  is_standalone: boolean;
  assessable: boolean;
  not_assessable_reason: string | null;
  filtered_out: boolean;
  filter_reason: string | null;
  width: number | null;
  height: number | null;
  image_format: string | null;
  mime_type: string | null;
  size_bytes: number | null;
  sha256: string | null;
  perceptual_hash: string | null;
  is_exact_duplicate: boolean;
  duplicate_of_image_id: string | null;
  near_duplicate_of_image_id: string | null;
  near_duplicate_hamming_distance: number | null;
  thumbnail_url: string | null;
  metadata_json: Record<string, unknown>;
  created_at: string;
  search_job: ImageSourceSearchJobRecord | null;
  primary_matches: ImageSourceCandidateRecord[];
}

export interface Stage2SummaryResponse {
  submission_id: string;
  competition_id: string;
  stage2_status: Stage2LifecycleStatus | string;
  run: Stage2RunRecord | null;
  naming_counts: Stage2NamingCounts;
  image_counts: Stage2ImageDiscoveryCounts;
  download_ready: boolean;
  events: ProcessingEventRecord[];
}

export interface Stage2ProgressResponse {
  submission_id: string;
  stage2_run_id: string | null;
  status: Stage2LifecycleStatus | string;
  current_operation: string | null;
  percentage_completion: number;
  steps: {
    naming?: string;
    image_extraction?: string;
    source_discovery?: string;
    packaging?: string;
    [key: string]: string | undefined;
  };
  is_temporary_iit_code: boolean;
  iit_code: string | null;
  event_code: string | null;
  renamed_files: number;
  total_files_inspected: number;
  total_images_discovered: number;
  images_analysed: number;
  error_message: string | null;
  updated_at: string;
}

export interface Stage2NamingListResponse {
  submission_id: string;
  stage2_run_id: string;
  iit_code: string;
  event_code: string;
  is_temporary_iit_code: boolean;
  iit_code_note: string | null;
  total: number;
  page: number;
  page_size: number;
  items: FileRenameOperationRecord[];
}

export interface Stage2NamingFileDetailResponse {
  submission_id: string;
  rename: FileRenameOperationRecord;
  stage2_operations: FileOperationRecord[];
}

export interface Stage2ImagesListResponse {
  submission_id: string;
  stage2_run_id: string;
  search_provider: string;
  provider_configured: boolean;
  provider_status_message: string | null;
  total: number;
  page: number;
  page_size: number;
  items: ExtractedImageWithDiscoveryRecord[];
}

export interface Stage2ImageDetailResponse {
  image: ExtractedImageWithDiscoveryRecord;
  all_candidates_count: number;
  internal_audit_candidates: ImageSourceCandidateRecord[];
}
