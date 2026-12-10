import { API_BASE_URL, apiGet } from './api';
import type {
  Stage2ImageDetailResponse,
  Stage2ImagesListResponse,
  Stage2NamingFileDetailResponse,
  Stage2NamingListResponse,
  Stage2ProgressResponse,
  Stage2SummaryResponse,
} from '../types/stage2';

export function fetchStage2Progress(
  submissionId: string,
  signal?: AbortSignal,
): Promise<Stage2ProgressResponse> {
  return apiGet<Stage2ProgressResponse>(
    `/api/v1/submissions/${submissionId}/stage2/progress`,
    signal,
  );
}

export function fetchStage2Summary(
  submissionId: string,
  signal?: AbortSignal,
): Promise<Stage2SummaryResponse> {
  return apiGet<Stage2SummaryResponse>(
    `/api/v1/submissions/${submissionId}/stage2`,
    signal,
  );
}

export function fetchStage2Naming(
  submissionId: string,
  page = 1,
  pageSize = 50,
  statusFilter?: string,
  signal?: AbortSignal,
): Promise<Stage2NamingListResponse> {
  const params = new URLSearchParams({
    page: String(page),
    page_size: String(pageSize),
  });
  if (statusFilter) params.set('status', statusFilter);
  return apiGet<Stage2NamingListResponse>(
    `/api/v1/submissions/${submissionId}/stage2/naming?${params.toString()}`,
    signal,
  );
}

export function fetchStage2NamingFileDetail(
  submissionId: string,
  fileId: string,
  signal?: AbortSignal,
): Promise<Stage2NamingFileDetailResponse> {
  return apiGet<Stage2NamingFileDetailResponse>(
    `/api/v1/submissions/${submissionId}/stage2/naming/${fileId}`,
    signal,
  );
}

export function fetchStage2Images(
  submissionId: string,
  page = 1,
  pageSize = 20,
  searchStatus?: string,
  signal?: AbortSignal,
): Promise<Stage2ImagesListResponse> {
  const params = new URLSearchParams({
    page: String(page),
    page_size: String(pageSize),
  });
  if (searchStatus) params.set('search_status', searchStatus);
  return apiGet<Stage2ImagesListResponse>(
    `/api/v1/submissions/${submissionId}/stage2/images?${params.toString()}`,
    signal,
  );
}

export function fetchStage2ImageDetail(
  submissionId: string,
  imageId: string,
  signal?: AbortSignal,
): Promise<Stage2ImageDetailResponse> {
  return apiGet<Stage2ImageDetailResponse>(
    `/api/v1/submissions/${submissionId}/stage2/images/${imageId}`,
    signal,
  );
}

export async function triggerStage2Run(
  submissionId: string,
): Promise<{ submission_id: string; job_id: string; status: string; message: string }> {
  const res = await fetch(`${API_BASE_URL}/api/v1/submissions/${submissionId}/stage2/run`, {
    method: 'POST',
    headers: { Accept: 'application/json' },
  });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(body?.message || body?.detail || `Failed to start Stage 2 (${res.status})`);
  }
  return body;
}

export function getStage2ThumbnailAbsoluteUrl(thumbnailPath: string | null): string | null {
  if (!thumbnailPath) return null;
  if (thumbnailPath.startsWith('http://') || thumbnailPath.startsWith('https://')) {
    return thumbnailPath;
  }
  return `${API_BASE_URL}${thumbnailPath}`;
}
