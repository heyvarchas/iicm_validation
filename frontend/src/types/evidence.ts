export type EvidenceCategory =
  | 'screenshot_timestamps'
  | 'portal_submission_timestamps'
  | 'alpha_map_proof'
  | 'official_stock_pack'
  | 'official_base_animation'
  | 'manual_evaluator_evidence';

export type EvidenceVerificationStatus =
  | 'pending'
  | 'matched'
  | 'unmatched'
  | 'verified'
  | 'rejected'
  | 'requires_review';

export interface EvidenceAuditLogRecord {
  id: string;
  evidence_id: string;
  submission_id: string | null;
  action: string;
  previous_status: string | null;
  new_status: string | null;
  note: string;
  details: Record<string, unknown>;
  created_at: string;
}

export interface OrganizerTimestampRecord {
  id: string;
  evidence_id: string;
  record_type: string;
  competition_id: string;
  submission_id: string | null;
  matched_file_id: string | null;
  participant_id: string | null;
  screenshot_identifier: string | null;
  official_timestamp: string | null;
  official_timestamp_raw: string;
  original_timezone: string | null;
  source_platform: string | null;
  source_filename: string | null;
  row_number: number | null;
  imported_at: string;
  organizer_notes: string;
  match_status: string;
  match_confidence: string;
  verification_status: EvidenceVerificationStatus;
  metadata: Record<string, unknown>;
  created_at: string;
  updated_at: string;
}

export interface OrganizerAssetFileRecord {
  id: string;
  evidence_id: string;
  competition_id: string;
  relative_path: string;
  filename: string;
  sha256: string;
  perceptual_hash: string | null;
  mime_type: string;
  detected_format: string;
  size_bytes: number;
  width: number | null;
  height: number | null;
  download_url: string;
  metadata: Record<string, unknown>;
  created_at: string;
}

export interface OrganizerEvidenceSummary {
  id: string;
  evidence_category: EvidenceCategory;
  competition_id: string;
  event_name: string;
  submission_id: string | null;
  participant_id: string | null;
  original_filename: string;
  sha256: string;
  size_bytes: number;
  mime_type: string;
  detected_format: string;
  source_type: string;
  source_platform: string | null;
  source_timestamp: string | null;
  source_timestamp_raw: string | null;
  source_timezone: string | null;
  imported_at: string;
  verification_status: EvidenceVerificationStatus;
  is_duplicate: boolean;
  duplicate_of_evidence_id: string | null;
  evaluator_notes: string;
  metadata: Record<string, unknown>;
  download_url: string;
  timestamp_records_count: number;
  asset_files_count: number;
  audit_log_count: number;
  created_at: string;
  updated_at: string;
}

export interface OrganizerEvidenceDetailResponse {
  evidence: OrganizerEvidenceSummary;
  integrity_verified: boolean;
  timestamp_records: OrganizerTimestampRecord[];
  asset_files: OrganizerAssetFileRecord[];
  audit_logs: EvidenceAuditLogRecord[];
  dependent_rule_ids: string[];
}

export interface EvidenceStatusCounts {
  total: number;
  pending: number;
  matched: number;
  unmatched: number;
  verified: number;
  rejected: number;
  requires_review: number;
}

export interface OrganizerEvidenceListResponse {
  total: number;
  page: number;
  page_size: number;
  counts: EvidenceStatusCounts;
  items: OrganizerEvidenceSummary[];
}

export interface EvidenceUploadResponse {
  evidence: OrganizerEvidenceSummary;
  message: string;
}

export interface TimestampImportResponse {
  evidence: OrganizerEvidenceSummary;
  summary: {
    total_rows: number;
    matched_rows: number;
    unmatched_rows: number;
    ambiguous_rows: number;
  };
  records: OrganizerTimestampRecord[];
  message: string;
}

export interface UnmatchedEvidenceQueueResponse {
  competition_id: string | null;
  unmatched_evidence_total: number;
  unmatched_timestamp_records_total: number;
  unmatched_evidence: OrganizerEvidenceSummary[];
  unmatched_timestamp_records: OrganizerTimestampRecord[];
}

export interface StockMatchRecord {
  match_type: 'exact_sha256' | 'visual_similarity_dhash' | string;
  organizer_evidence_id: string;
  organizer_evidence_filename: string;
  organizer_verification_status: string;
  asset_file_id: string;
  asset_filename: string;
  asset_relative_path: string;
  asset_sha256: string;
  submission_file_id: string | null;
  submission_filename: string | null;
  extracted_image_id: string | null;
  matched_sha256: string | null;
  hamming_distance: number | null;
  provenance_note: string;
}

export interface StockPackMatchSummary {
  packs_available: number;
  verified_packs_available: number;
  total_catalogued_assets: number;
  distinct_exact_sha256_count: number;
  distinct_verified_exact_sha256_count: number;
  distinct_visual_similarity_count: number;
  exact_sha256_matches: StockMatchRecord[];
  visual_similarity_matches: StockMatchRecord[];
}

export interface OrganizerAssetInventoryResponse {
  competition_id: string | null;
  submission_id: string | null;
  total_packs: number;
  total_assets: number;
  packs: OrganizerEvidenceSummary[];
  assets: OrganizerAssetFileRecord[];
  submission_matches: StockPackMatchSummary | null;
}

export interface BaseAnimationComparison {
  evidence_id: string;
  filename: string;
  sha256: string;
  verification_status: string;
  event_name: string;
  evaluator_notes: string;
  base_download_url: string;
  base_video_metadata: Record<string, unknown>;
  submitted_video_file_id: string | null;
  submitted_video_filename: string | null;
  submitted_video_sha256: string | null;
  submitted_video_download_url: string | null;
  submitted_video_metadata: Record<string, unknown>;
  factual_comparison: Record<string, unknown>;
  limitations_notice: string;
}

export interface BaseAnimationsListResponse {
  competition_id: string | null;
  submission_id: string | null;
  total: number;
  items: BaseAnimationComparison[];
}

export interface EvidenceRequirementStatus {
  category: EvidenceCategory;
  label: string;
  scope: string;
  dependent_rule_ids: string[];
  description: string;
  status: 'verified' | 'present_unverified' | 'missing' | string;
  linked_evidence_count: number;
  linked_record_count: number;
  verified_count: number;
}

export interface SubmissionEvidenceOverviewResponse {
  submission_id: string;
  competition_id: string;
  competition_name: string;
  validator_uploaded_at: string;
  evidence_items: OrganizerEvidenceSummary[];
  timestamp_records: OrganizerTimestampRecord[];
  requirements: EvidenceRequirementStatus[];
  missing_categories: string[];
  unmatched_competition_evidence_count: number;
  unmatched_competition_timestamp_records_count: number;
  stock_pack_matches: StockPackMatchSummary;
  base_animation_comparisons: BaseAnimationComparison[];
}
