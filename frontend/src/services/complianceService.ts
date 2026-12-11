import { API_BASE_URL, apiGet } from './api';
import type {
  ComplianceProgressResponse,
  ComplianceRulesListResponse,
  ComplianceSummaryResponse,
  ComplianceTriggerResponse,
  HumanReviewCreateRequest,
  HumanReviewCreateResponse,
  HumanReviewsListResponse,
  RuleEvaluationDetailResponse,
} from '../types/compliance';

export function fetchComplianceSummary(
  submissionId: string,
  signal?: AbortSignal,
): Promise<ComplianceSummaryResponse> {
  return apiGet<ComplianceSummaryResponse>(
    `/api/v1/submissions/${encodeURIComponent(submissionId)}/compliance`,
    signal,
  );
}

export function fetchComplianceProgress(
  submissionId: string,
  signal?: AbortSignal,
): Promise<ComplianceProgressResponse> {
  return apiGet<ComplianceProgressResponse>(
    `/api/v1/submissions/${encodeURIComponent(submissionId)}/compliance/progress`,
    signal,
  );
}

export async function triggerComplianceRun(
  submissionId: string,
): Promise<ComplianceTriggerResponse> {
  const response = await fetch(
    `${API_BASE_URL}/api/v1/submissions/${encodeURIComponent(submissionId)}/compliance/run`,
    {
      method: 'POST',
      headers: { Accept: 'application/json' },
    },
  );
  if (!response.ok) {
    let message = `Compliance trigger failed (${response.status})`;
    try {
      const parsed = (await response.json()) as { message?: string };
      if (parsed.message) message = parsed.message;
    } catch {
      // ignore non-JSON body
    }
    throw new Error(message);
  }
  return (await response.json()) as ComplianceTriggerResponse;
}

export async function rerunComplianceWithEvidence(
  submissionId: string,
  sync = false,
): Promise<ComplianceTriggerResponse> {
  const qs = sync ? '?sync=true' : '';
  const response = await fetch(
    `${API_BASE_URL}/api/v1/submissions/${encodeURIComponent(submissionId)}/compliance/rerun${qs}`,
    {
      method: 'POST',
      headers: { Accept: 'application/json' },
    },
  );
  if (!response.ok) {
    let message = `Compliance rerun failed (${response.status})`;
    try {
      const parsed = (await response.json()) as { message?: string };
      if (parsed.message) message = parsed.message;
    } catch {
      // ignore non-JSON body
    }
    throw new Error(message);
  }
  return (await response.json()) as ComplianceTriggerResponse;
}

export function fetchComplianceRules(
  submissionId: string,
  params?: {
    status?: string;
    category?: string;
    severity?: string;
    requires_human_review?: boolean;
    search?: string;
    page?: number;
    page_size?: number;
  },
  signal?: AbortSignal,
): Promise<ComplianceRulesListResponse> {
  const search = new URLSearchParams();
  if (params?.status) search.set('status', params.status);
  if (params?.category) search.set('category', params.category);
  if (params?.severity) search.set('severity', params.severity);
  if (params?.requires_human_review !== undefined) {
    search.set('requires_human_review', String(params.requires_human_review));
  }
  if (params?.search) search.set('search', params.search);
  if (params?.page) search.set('page', String(params.page));
  if (params?.page_size) search.set('page_size', String(params.page_size));
  const qs = search.toString();
  return apiGet<ComplianceRulesListResponse>(
    `/api/v1/submissions/${encodeURIComponent(submissionId)}/compliance/rules${qs ? `?${qs}` : ''}`,
    signal,
  );
}

export function fetchComplianceRuleDetail(
  submissionId: string,
  ruleId: string,
  signal?: AbortSignal,
): Promise<RuleEvaluationDetailResponse> {
  return apiGet<RuleEvaluationDetailResponse>(
    `/api/v1/submissions/${encodeURIComponent(submissionId)}/compliance/rules/${encodeURIComponent(ruleId)}`,
    signal,
  );
}

export async function submitHumanReview(
  submissionId: string,
  payload: HumanReviewCreateRequest,
): Promise<HumanReviewCreateResponse> {
  const response = await fetch(
    `${API_BASE_URL}/api/v1/submissions/${encodeURIComponent(submissionId)}/compliance/reviews`,
    {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        Accept: 'application/json',
      },
      body: JSON.stringify(payload),
    },
  );
  if (!response.ok) {
    let message = `Failed to save human review (${response.status})`;
    try {
      const parsed = (await response.json()) as { message?: string };
      if (parsed.message) message = parsed.message;
    } catch {
      // ignore non-JSON body
    }
    throw new Error(message);
  }
  return (await response.json()) as HumanReviewCreateResponse;
}

export function fetchHumanReviews(
  submissionId: string,
  params?: { rule_id?: string; page?: number; page_size?: number },
  signal?: AbortSignal,
): Promise<HumanReviewsListResponse> {
  const search = new URLSearchParams();
  if (params?.rule_id) search.set('rule_id', params.rule_id);
  if (params?.page) search.set('page', String(params.page));
  if (params?.page_size) search.set('page_size', String(params.page_size));
  const qs = search.toString();
  return apiGet<HumanReviewsListResponse>(
    `/api/v1/submissions/${encodeURIComponent(submissionId)}/compliance/reviews${qs ? `?${qs}` : ''}`,
    signal,
  );
}

export function getComplianceReportDownloadUrl(
  submissionId: string,
  format: 'pdf' | 'json' = 'pdf',
): string {
  return `${API_BASE_URL}/api/v1/submissions/${encodeURIComponent(submissionId)}/compliance/report?format=${format}&download=true`;
}
