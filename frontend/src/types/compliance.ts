import type { ProcessingEventRecord } from './submission';

export type RuleComplianceStatus =
  | 'compliant'
  | 'violation'
  | 'potential_violation'
  | 'manual_review'
  | 'not_verifiable'
  | 'not_applicable';

export type OverallComplianceStatus =
  | 'compliant'
  | 'compliant_with_observations'
  | 'requires_review'
  | 'potential_violations'
  | 'non_compliant'
  | 'evaluation_incomplete';

export type HumanReviewDecision =
  | 'pending_review'
  | 'confirmed_by_evaluator'
  | 'dismissed_by_evaluator'
  | 'needs_additional_information';

export interface ComplianceCounts {
  total_rules_in_competition: number;
  total_applicable_rules: number;
  compliant_rules: number;
  confirmed_violations: number;
  potential_violations: number;
  manual_review_findings: number;
  not_verifiable_rules: number;
  not_applicable_rules: number;
  rules_requiring_human_review: number;
  deterministic_verified_denominator: number;
  deterministic_compliance_ratio: number | null;
  verification_coverage_ratio: number | null;
  methodology_note: string;
}

export interface ComplianceRunRecord {
  id: string;
  submission_id: string;
  competition_id: string;
  stage2_run_id: string | null;
  stage5_run_id: string | null;
  run_number: number;
  evaluation_status: string;
  current_operation: string | null;
  job_id: string | null;
  overall_status: OverallComplianceStatus;
  overall_status_reason: string;
  stage1_available: boolean;
  stage2_available: boolean;
  stage5_available: boolean;
  partial_evidence_warning: string | null;
  json_report_available: boolean;
  pdf_report_available: boolean;
  iit_code: string | null;
  iit_code_status: string | null;
  event_code: string | null;
  organizer_evidence_summary?: Record<string, unknown>;
  error_message: string | null;
  started_at: string | null;
  completed_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface ComplianceEvidenceRecord {
  id: string;
  rule_evaluation_id: string;
  source_stage: string;
  source_file_id: string | null;
  source_filename: string | null;
  evidence_type: string;
  evidence_description: string;
  technical_details: Record<string, unknown>;
  document_page: number | null;
  video_timestamp_seconds: number | null;
  rulebook_page: number | null;
  created_at: string;
}

export interface HumanReviewRecord {
  id: string;
  rule_evaluation_id: string;
  evaluation_run_id: string;
  submission_id: string;
  rule_id: string;
  reviewer_decision: HumanReviewDecision;
  previous_decision: HumanReviewDecision | null;
  reviewer_note: string;
  related_evidence_ids: string[];
  automated_status_snapshot: RuleComplianceStatus;
  reviewed_at: string;
  created_at: string;
}

export interface PenaltySummaryRecord {
  penalty_id: string;
  penalty_name: string;
  penalty_wording: string;
  penalty_page: number | null;
  penalty_condition: string | null;
  details: Record<string, unknown>;
}

export interface RuleEvaluationRecord {
  id: string;
  evaluation_run_id: string;
  submission_id: string;
  competition_id: string;
  rule_id: string;
  rule_title: string;
  rule_category: string;
  rule_policy_status: string;
  rulebook_page: number;
  rule_number: string | null;
  original_wording: string;
  interpretation: string;
  applicability: string;
  applicability_reason: string;
  compliance_status: RuleComplianceStatus;
  severity: string;
  explanation: string;
  requires_human_review: boolean;
  manual_review_action: string | null;
  is_ambiguous: boolean;
  ambiguity_notes: string | null;
  conflicting_rule_ids: string[];
  related_file_ids: string[];
  related_stages: string[];
  used_organizer_evidence?: boolean;
  penalty: PenaltySummaryRecord | null;
  latest_review_decision: HumanReviewDecision;
  evidence_count: number;
  review_count: number;
  evaluated_at: string;
}

export interface RuleEvaluationDetailResponse {
  submission_id: string;
  rule_evaluation: RuleEvaluationRecord;
  evidence: ComplianceEvidenceRecord[];
  reviews: HumanReviewRecord[];
}

export interface ComplianceRulesListResponse {
  submission_id: string;
  evaluation_run_id: string;
  competition_id: string;
  total: number;
  page: number;
  page_size: number;
  items: RuleEvaluationRecord[];
}

export interface ComplianceSummaryResponse {
  submission_id: string;
  competition_id: string;
  competition_name: string;
  compliance_status: string;
  overall_status: OverallComplianceStatus;
  overall_status_reason: string;
  run: ComplianceRunRecord | null;
  counts: ComplianceCounts;
  json_report_ready: boolean;
  pdf_report_ready: boolean;
  pdf_report_download_url: string | null;
  json_report_download_url: string | null;
  mandatory_disclaimer: string;
  events: ProcessingEventRecord[];
}

export interface ComplianceProgressResponse {
  submission_id: string;
  evaluation_run_id: string | null;
  status: string;
  overall_status: OverallComplianceStatus;
  current_operation: string | null;
  percentage_completion: number;
  steps: Record<string, string>;
  total_applicable_rules: number;
  compliant_rules: number;
  confirmed_violations: number;
  potential_violations: number;
  manual_review_findings: number;
  not_verifiable_rules: number;
  error_message: string | null;
  updated_at: string;
}

export interface ComplianceTriggerResponse {
  submission_id: string;
  job_id: string;
  status: string;
  message: string;
  compliance_run_id?: string | null;
  run_number?: number | null;
  organizer_evidence_audited_count?: number;
}

export interface HumanReviewCreateRequest {
  rule_id: string;
  reviewer_decision: HumanReviewDecision;
  reviewer_note: string;
  related_evidence_ids?: string[];
}

export interface HumanReviewCreateResponse {
  submission_id: string;
  review: HumanReviewRecord;
  rule_evaluation: RuleEvaluationRecord;
  message: string;
}

export interface HumanReviewsListResponse {
  submission_id: string;
  total: number;
  page: number;
  page_size: number;
  items: HumanReviewRecord[];
}
