import { API_BASE_URL, apiGet } from './api';
import type {
  Stage5FileDetailResponse,
  Stage5FilesListResponse,
  Stage5ProgressResponse,
  Stage5SummaryResponse,
} from '../types/stage5';

export function fetchStage5Progress(
  submissionId: string,
  signal?: AbortSignal,
): Promise<Stage5ProgressResponse> {
  return apiGet<Stage5ProgressResponse>(
    `/api/v1/submissions/${submissionId}/stage5/progress`,
    signal,
  );
}

export function fetchStage5Summary(
  submissionId: string,
  signal?: AbortSignal,
): Promise<Stage5SummaryResponse> {
  return apiGet<Stage5SummaryResponse>(
    `/api/v1/submissions/${submissionId}/stage5`,
    signal,
  );
}

export function fetchStage5Files(
  submissionId: string,
  page = 1,
  pageSize = 50,
  options?: { status?: string; redFlagOnly?: boolean },
  signal?: AbortSignal,
): Promise<Stage5FilesListResponse> {
  const params = new URLSearchParams({
    page: String(page),
    page_size: String(pageSize),
  });
  if (options?.status) params.set('status', options.status);
  if (options?.redFlagOnly) params.set('red_flag_only', 'true');
  return apiGet<Stage5FilesListResponse>(
    `/api/v1/submissions/${submissionId}/stage5/files?${params.toString()}`,
    signal,
  );
}

export function fetchStage5FileDetail(
  submissionId: string,
  fileId: string,
  signal?: AbortSignal,
): Promise<Stage5FileDetailResponse> {
  return apiGet<Stage5FileDetailResponse>(
    `/api/v1/submissions/${submissionId}/stage5/files/${fileId}`,
    signal,
  );
}

export function fetchStage5ReportJson(
  submissionId: string,
  signal?: AbortSignal,
): Promise<Record<string, unknown>> {
  return apiGet<Record<string, unknown>>(
    `/api/v1/submissions/${submissionId}/stage5/report`,
    signal,
  );
}

export async function triggerStage5Run(
  submissionId: string,
): Promise<{ submission_id: string; job_id: string; status: string; message: string }> {
  const res = await fetch(`${API_BASE_URL}/api/v1/submissions/${submissionId}/stage5/run`, {
    method: 'POST',
    headers: { Accept: 'application/json' },
  });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(body?.message || body?.detail || `Failed to start Stage 5 (${res.status})`);
  }
  return body;
}

export function getStage5ReportDownloadUrl(submissionId: string): string {
  return `${API_BASE_URL}/api/v1/submissions/${submissionId}/stage5/report?download=true`;
}
