import { API_BASE_URL, apiGet } from './api';
import type {
  BaseAnimationsListResponse,
  EvidenceCategory,
  EvidenceUploadResponse,
  EvidenceVerificationStatus,
  OrganizerAssetInventoryResponse,
  OrganizerEvidenceDetailResponse,
  OrganizerEvidenceListResponse,
  SubmissionEvidenceOverviewResponse,
  TimestampImportResponse,
  UnmatchedEvidenceQueueResponse,
} from '../types/evidence';
import type { SubmissionRecord } from '../types/submission';

async function parseErrorMessage(response: Response, fallback: string): Promise<string> {
  try {
    const parsed = (await response.json()) as { message?: string };
    if (parsed.message) return parsed.message;
  } catch {
    // ignore
  }
  return `${fallback} (${response.status})`;
}

export function resolveBackendAssetUrl(relativeOrAbsoluteUrl: string): string {
  if (relativeOrAbsoluteUrl.startsWith('http://') || relativeOrAbsoluteUrl.startsWith('https://')) {
    return relativeOrAbsoluteUrl;
  }
  const normalized = relativeOrAbsoluteUrl.startsWith('/')
    ? relativeOrAbsoluteUrl
    : `/${relativeOrAbsoluteUrl}`;
  return `${API_BASE_URL}${normalized}`;
}

export function fetchEvidenceList(
  params?: {
    category?: string;
    competition_id?: string;
    submission_id?: string;
    participant_id?: string;
    verification_status?: string;
    unmatched_only?: boolean;
    search?: string;
    page?: number;
    page_size?: number;
  },
  signal?: AbortSignal,
): Promise<OrganizerEvidenceListResponse> {
  const qs = new URLSearchParams();
  if (params?.category) qs.set('category', params.category);
  if (params?.competition_id) qs.set('competition_id', params.competition_id);
  if (params?.submission_id) qs.set('submission_id', params.submission_id);
  if (params?.participant_id) qs.set('participant_id', params.participant_id);
  if (params?.verification_status) qs.set('verification_status', params.verification_status);
  if (params?.unmatched_only) qs.set('unmatched_only', 'true');
  if (params?.search) qs.set('search', params.search);
  if (params?.page) qs.set('page', String(params.page));
  if (params?.page_size) qs.set('page_size', String(params.page_size));
  const query = qs.toString();
  return apiGet<OrganizerEvidenceListResponse>(
    `/api/v1/evidence${query ? `?${query}` : ''}`,
    signal,
  );
}

export function fetchUnmatchedEvidenceQueue(
  params?: { competition_id?: string; category?: string },
  signal?: AbortSignal,
): Promise<UnmatchedEvidenceQueueResponse> {
  const qs = new URLSearchParams();
  if (params?.competition_id) qs.set('competition_id', params.competition_id);
  if (params?.category) qs.set('category', params.category);
  const query = qs.toString();
  return apiGet<UnmatchedEvidenceQueueResponse>(
    `/api/v1/evidence/unmatched${query ? `?${query}` : ''}`,
    signal,
  );
}

export function fetchEvidenceDetail(
  evidenceId: string,
  signal?: AbortSignal,
): Promise<OrganizerEvidenceDetailResponse> {
  return apiGet<OrganizerEvidenceDetailResponse>(
    `/api/v1/evidence/${encodeURIComponent(evidenceId)}`,
    signal,
  );
}

export function fetchSubmissionEvidenceOverview(
  submissionId: string,
  signal?: AbortSignal,
): Promise<SubmissionEvidenceOverviewResponse> {
  return apiGet<SubmissionEvidenceOverviewResponse>(
    `/api/v1/evidence/submissions/${encodeURIComponent(submissionId)}/overview`,
    signal,
  );
}

export function fetchOrganizerAssets(
  params?: { competition_id?: string; submission_id?: string; evidence_id?: string },
  signal?: AbortSignal,
): Promise<OrganizerAssetInventoryResponse> {
  const qs = new URLSearchParams();
  if (params?.competition_id) qs.set('competition_id', params.competition_id);
  if (params?.submission_id) qs.set('submission_id', params.submission_id);
  if (params?.evidence_id) qs.set('evidence_id', params.evidence_id);
  const query = qs.toString();
  return apiGet<OrganizerAssetInventoryResponse>(
    `/api/v1/evidence/assets${query ? `?${query}` : ''}`,
    signal,
  );
}

export function fetchBaseAnimations(
  params?: { competition_id?: string; submission_id?: string },
  signal?: AbortSignal,
): Promise<BaseAnimationsListResponse> {
  const qs = new URLSearchParams();
  if (params?.competition_id) qs.set('competition_id', params.competition_id);
  if (params?.submission_id) qs.set('submission_id', params.submission_id);
  const query = qs.toString();
  return apiGet<BaseAnimationsListResponse>(
    `/api/v1/evidence/base-animations${query ? `?${query}` : ''}`,
    signal,
  );
}

export async function fetchRecentSubmissionsForSelect(
  competitionId?: string,
  signal?: AbortSignal,
): Promise<SubmissionRecord[]> {
  const qs = new URLSearchParams({ limit: '50' });
  if (competitionId) qs.set('competition_id', competitionId);
  const res = await apiGet<{ total: number; submissions: SubmissionRecord[] }>(
    `/api/v1/submissions?${qs.toString()}`,
    signal,
  );
  return res.submissions;
}

export async function uploadEvidenceFile(payload: {
  file: File;
  evidence_category: EvidenceCategory;
  competition_id: string;
  submission_id?: string;
  participant_id?: string;
  source_platform?: string;
  source_timestamp?: string;
  source_timezone?: string;
  evaluator_notes?: string;
  target_rule_ids?: string;
}): Promise<EvidenceUploadResponse> {
  const form = new FormData();
  form.append('file', payload.file);
  form.append('evidence_category', payload.evidence_category);
  form.append('competition_id', payload.competition_id);
  if (payload.submission_id) form.append('submission_id', payload.submission_id);
  if (payload.participant_id) form.append('participant_id', payload.participant_id);
  if (payload.source_platform) form.append('source_platform', payload.source_platform);
  if (payload.source_timestamp) form.append('source_timestamp', payload.source_timestamp);
  if (payload.source_timezone) form.append('source_timezone', payload.source_timezone);
  if (payload.evaluator_notes) form.append('evaluator_notes', payload.evaluator_notes);
  if (payload.target_rule_ids) form.append('target_rule_ids', payload.target_rule_ids);

  const response = await fetch(`${API_BASE_URL}/api/v1/evidence/upload`, {
    method: 'POST',
    body: form,
  });
  if (!response.ok) {
    throw new Error(await parseErrorMessage(response, 'Evidence upload failed'));
  }
  return (await response.json()) as EvidenceUploadResponse;
}

export async function importTimestampsFile(payload: {
  file: File;
  evidence_category: 'screenshot_timestamps' | 'portal_submission_timestamps';
  competition_id: string;
  submission_id?: string;
  source_platform?: string;
  evaluator_notes?: string;
}): Promise<TimestampImportResponse> {
  const form = new FormData();
  form.append('file', payload.file);
  form.append('evidence_category', payload.evidence_category);
  form.append('competition_id', payload.competition_id);
  if (payload.submission_id) form.append('submission_id', payload.submission_id);
  if (payload.source_platform) form.append('source_platform', payload.source_platform);
  if (payload.evaluator_notes) form.append('evaluator_notes', payload.evaluator_notes);

  const response = await fetch(`${API_BASE_URL}/api/v1/evidence/imports/timestamps`, {
    method: 'POST',
    body: form,
  });
  if (!response.ok) {
    throw new Error(await parseErrorMessage(response, 'Timestamp import failed'));
  }
  return (await response.json()) as TimestampImportResponse;
}

export async function associateEvidence(
  evidenceId: string,
  payload: {
    submission_id?: string | null;
    participant_id?: string | null;
    timestamp_record_id?: string | null;
    matched_file_id?: string | null;
    note?: string;
  },
): Promise<OrganizerEvidenceDetailResponse> {
  const response = await fetch(
    `${API_BASE_URL}/api/v1/evidence/${encodeURIComponent(evidenceId)}/associate`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
      body: JSON.stringify(payload),
    },
  );
  if (!response.ok) {
    throw new Error(await parseErrorMessage(response, 'Evidence association failed'));
  }
  return (await response.json()) as OrganizerEvidenceDetailResponse;
}

export async function verifyEvidence(
  evidenceId: string,
  payload: {
    verification_status: EvidenceVerificationStatus;
    evaluator_notes?: string;
    timestamp_record_ids?: string[];
  },
): Promise<OrganizerEvidenceDetailResponse> {
  const response = await fetch(
    `${API_BASE_URL}/api/v1/evidence/${encodeURIComponent(evidenceId)}/verify`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
      body: JSON.stringify(payload),
    },
  );
  if (!response.ok) {
    throw new Error(await parseErrorMessage(response, 'Evidence verification failed'));
  }
  return (await response.json()) as OrganizerEvidenceDetailResponse;
}

export async function addEvidenceNote(
  evidenceId: string,
  note: string,
): Promise<OrganizerEvidenceDetailResponse> {
  const response = await fetch(
    `${API_BASE_URL}/api/v1/evidence/${encodeURIComponent(evidenceId)}/notes`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
      body: JSON.stringify({ note }),
    },
  );
  if (!response.ok) {
    throw new Error(await parseErrorMessage(response, 'Failed to add evaluator note'));
  }
  return (await response.json()) as OrganizerEvidenceDetailResponse;
}
