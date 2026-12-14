import type {
  ImageSourceCandidateRecord,
  ImageSourceSearchJobRecord,
} from '../types/stage2';

const COPYSEEKER_UNRANKED_SITE_RANK = 1000001;

export function isUnscoredSourceProvider(
  searchProvider: string | null | undefined,
  candidate?: Pick<ImageSourceCandidateRecord, 'confidence_classification' | 'evidence_json'>,
  job?: Pick<ImageSourceSearchJobRecord, 'search_provider' | 'raw_evidence_json'> | null,
): boolean {
  const provider = (job?.search_provider || searchProvider || '').trim().toLowerCase();
  if (provider === 'copyseeker') {
    return true;
  }
  if (candidate?.evidence_json?.confidence_applicable === false) {
    return true;
  }
  if (candidate?.confidence_classification === 'provider_match') {
    return true;
  }
  if (job?.raw_evidence_json?.confidence_threshold_applied === false) {
    return true;
  }
  return false;
}

export function getCopyseekerSiteRank(
  candidate: Pick<ImageSourceCandidateRecord, 'evidence_json'>,
): number | null {
  const raw = candidate.evidence_json?.copyseeker_site_rank;
  if (
    typeof raw === 'number' &&
    Number.isFinite(raw) &&
    raw >= 1 &&
    raw < COPYSEEKER_UNRANKED_SITE_RANK
  ) {
    return Math.trunc(raw);
  }
  return null;
}

export interface PrimaryMatchDisplayInfo {
  showScore: boolean;
  scoreLabel: string | null;
  providerOrderLabel: string;
  siteRankLabel: string | null;
  matchTypeLabel: string;
}

export function formatPrimaryMatchDisplay(
  candidate: Pick<
    ImageSourceCandidateRecord,
    'rank' | 'similarity_score' | 'match_type' | 'confidence_classification' | 'evidence_json'
  >,
  searchProvider: string | null | undefined,
  job?: Pick<ImageSourceSearchJobRecord, 'search_provider' | 'raw_evidence_json'> | null,
): PrimaryMatchDisplayInfo {
  const unscored = isUnscoredSourceProvider(searchProvider, candidate, job);
  const siteRank = unscored ? getCopyseekerSiteRank(candidate) : null;
  return {
    showScore: !unscored,
    scoreLabel: unscored ? null : `${(candidate.similarity_score * 100).toFixed(0)}/100`,
    providerOrderLabel: `Provider order #${candidate.rank}`,
    siteRankLabel: siteRank !== null ? `Site rank #${siteRank.toLocaleString('en-US')}` : null,
    matchTypeLabel: candidate.match_type.replace(/_/g, ' '),
  };
}

export function formatAuditCandidateHeader(
  candidate: Pick<
    ImageSourceCandidateRecord,
    'rank' | 'similarity_score' | 'confidence_classification' | 'evidence_json'
  >,
  searchProvider: string | null | undefined,
  job?: Pick<ImageSourceSearchJobRecord, 'search_provider' | 'raw_evidence_json'> | null,
): string {
  const unscored = isUnscoredSourceProvider(searchProvider, candidate, job);
  if (unscored) {
    const siteRank = getCopyseekerSiteRank(candidate);
    const sitePart = siteRank !== null ? ` (site rank #${siteRank.toLocaleString('en-US')})` : '';
    return `#${candidate.rank} [${candidate.confidence_classification}]${sitePart}`;
  }
  return `#${candidate.rank} [${candidate.confidence_classification}] (${candidate.similarity_score})`;
}

export function getMissingProviderFallbackHint(
  searchProvider: string | null | undefined,
): string {
  const provider = (searchProvider || '').trim().toLowerCase();
  if (provider === 'copyseeker') {
    return 'Configure COPYSEEKER_API_KEY in .env to enable live online source discovery with Copyseeker. No placeholder URLs have been fabricated.';
  }
  if (provider === 'google_vision') {
    return 'Configure GOOGLE_VISION_API_KEY in .env to enable live online source discovery with Google Cloud Vision. No placeholder URLs have been fabricated.';
  }
  if (provider === 'tineye') {
    return 'Configure TINEYE_API_KEY in .env to enable live online source discovery with TinEye. No placeholder URLs have been fabricated.';
  }
  return 'Configure REVERSE_IMAGE_SEARCH_PROVIDER and the corresponding provider API key (for example, COPYSEEKER_API_KEY) in .env to enable live online source discovery. No placeholder URLs have been fabricated.';
}
