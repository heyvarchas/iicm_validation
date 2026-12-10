import type {
  AmbiguitiesResponse,
  CompetitionDetailResponse,
  CompetitionListResponse,
  RulesHealthResponse,
} from '../types/rules';
import { apiGet } from './api';

export function fetchCompetitions(signal?: AbortSignal): Promise<CompetitionListResponse> {
  return apiGet<CompetitionListResponse>('/api/v1/competitions', signal);
}

export function fetchCompetitionDetail(
  competitionId: string,
  signal?: AbortSignal,
): Promise<CompetitionDetailResponse> {
  return apiGet<CompetitionDetailResponse>(
    `/api/v1/competitions/${encodeURIComponent(competitionId)}`,
    signal,
  );
}

export function fetchRuleAmbiguities(
  competitionId?: string,
  signal?: AbortSignal,
): Promise<AmbiguitiesResponse> {
  const query = competitionId
    ? `?competition_id=${encodeURIComponent(competitionId)}`
    : '';
  return apiGet<AmbiguitiesResponse>(`/api/v1/rules/ambiguities${query}`, signal);
}

export function fetchRulesHealth(signal?: AbortSignal): Promise<RulesHealthResponse> {
  return apiGet<RulesHealthResponse>('/api/v1/rules/health', signal);
}
