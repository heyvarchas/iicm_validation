import { API_BASE_URL, apiGet } from './api';
import type {
  SelectedUploadItem,
  Stage1SummaryResponse,
  SubmissionCreateResponse,
  SubmissionFileDetailResponse,
  SubmissionListResponse,
  SubmissionProgressResponse,
  SubmissionRecord,
} from '../types/submission';

export function uploadSubmission(
  competitionId: string,
  items: SelectedUploadItem[],
  onProgress?: (percent: number) => void,
): Promise<SubmissionCreateResponse> {
  return new Promise((resolve, reject) => {
    const formData = new FormData();
    formData.append('competition_id', competitionId);

    for (const item of items) {
      formData.append('files', item.file, item.file.name);
      formData.append('relative_paths', item.relativePath);
    }

    const xhr = new XMLHttpRequest();
    xhr.open('POST', `${API_BASE_URL}/api/v1/submissions`);
    xhr.setRequestHeader('Accept', 'application/json');

    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable && onProgress) {
        const pct = Math.min(100, Math.round((event.loaded / event.total) * 100));
        onProgress(pct);
      }
    };

    xhr.onload = () => {
      try {
        const parsed = JSON.parse(xhr.responseText || '{}');
        if (xhr.status >= 200 && xhr.status < 300) {
          if (onProgress) onProgress(100);
          resolve(parsed as SubmissionCreateResponse);
        } else {
          const msg =
            parsed?.message ||
            parsed?.detail ||
            `Upload failed (${xhr.status} ${xhr.statusText})`;
          reject(new Error(msg));
        }
      } catch {
        reject(new Error(`Upload failed (${xhr.status} ${xhr.statusText})`));
      }
    };

    xhr.onerror = () => {
      reject(new Error('Network error while uploading submission to backend API.'));
    };

    xhr.send(formData);
  });
}

export function fetchRecentSubmissions(
  limit = 10,
  signal?: AbortSignal,
): Promise<SubmissionListResponse> {
  return apiGet<SubmissionListResponse>(`/api/v1/submissions?limit=${limit}`, signal);
}

export function fetchSubmission(
  submissionId: string,
  signal?: AbortSignal,
): Promise<SubmissionRecord> {
  return apiGet<SubmissionRecord>(`/api/v1/submissions/${submissionId}`, signal);
}

export function fetchSubmissionProgress(
  submissionId: string,
  signal?: AbortSignal,
): Promise<SubmissionProgressResponse> {
  return apiGet<SubmissionProgressResponse>(
    `/api/v1/submissions/${submissionId}/progress`,
    signal,
  );
}

export function fetchStage1Summary(
  submissionId: string,
  signal?: AbortSignal,
): Promise<Stage1SummaryResponse> {
  return apiGet<Stage1SummaryResponse>(
    `/api/v1/submissions/${submissionId}/stage1`,
    signal,
  );
}

export function fetchFileDetail(
  submissionId: string,
  fileId: string,
  signal?: AbortSignal,
): Promise<SubmissionFileDetailResponse> {
  return apiGet<SubmissionFileDetailResponse>(
    `/api/v1/submissions/${submissionId}/files/${fileId}`,
    signal,
  );
}

export function getProcessedDownloadUrl(submissionId: string): string {
  return `${API_BASE_URL}/api/v1/submissions/${submissionId}/download`;
}
