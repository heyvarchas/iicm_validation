import assert from 'node:assert/strict';
import test from 'node:test';

import {
  formatAuditCandidateHeader,
  formatPrimaryMatchDisplay,
  getCopyseekerSiteRank,
  getMissingProviderFallbackHint,
  isUnscoredSourceProvider,
} from '../src/utils/stage2SourceDisplay.ts';

test('Copyseeker results omit similarity/confidence score and never display 0/100', () => {
  const copyseekerRanked = {
    rank: 1,
    similarity_score: 0.0,
    match_type: 'copyseeker_page_match',
    confidence_classification: 'provider_match',
    evidence_json: {
      confidence_applicable: false,
      copyseeker_site_rank: 45000,
    },
  };
  const copyseekerJob = {
    search_provider: 'copyseeker',
    raw_evidence_json: { confidence_threshold_applied: false },
  };

  assert.equal(isUnscoredSourceProvider('copyseeker', copyseekerRanked, copyseekerJob), true);
  assert.equal(getCopyseekerSiteRank(copyseekerRanked), 45000);

  const display = formatPrimaryMatchDisplay(copyseekerRanked, 'copyseeker', copyseekerJob);
  assert.equal(display.showScore, false);
  assert.equal(display.scoreLabel, null);
  assert.equal(display.providerOrderLabel, 'Provider order #1');
  assert.equal(display.siteRankLabel, 'Site rank #45,000');
  assert.equal(display.matchTypeLabel, 'copyseeker page match');

  const auditHeader = formatAuditCandidateHeader(copyseekerRanked, 'copyseeker', copyseekerJob);
  assert.equal(auditHeader, '#1 [provider_match] (site rank #45,000)');
  assert.ok(!auditHeader.includes('0/100'));
  assert.ok(!auditHeader.includes('(0)'));
});

test('Copyseeker unranked site (1000001) omits site rank and confidence score', () => {
  const unranked = {
    rank: 2,
    similarity_score: 0.0,
    match_type: 'copyseeker_page_match',
    confidence_classification: 'provider_match',
    evidence_json: {
      confidence_applicable: false,
      copyseeker_site_rank: 1000001,
    },
  };

  assert.equal(getCopyseekerSiteRank(unranked), null);
  const display = formatPrimaryMatchDisplay(unranked, 'copyseeker', null);
  assert.equal(display.showScore, false);
  assert.equal(display.scoreLabel, null);
  assert.equal(display.providerOrderLabel, 'Provider order #2');
  assert.equal(display.siteRankLabel, null);

  assert.equal(formatAuditCandidateHeader(unranked, 'copyseeker', null), '#2 [provider_match]');
});

test('confidence_applicable=false omits score even without provider name', () => {
  const cand = {
    rank: 1,
    similarity_score: 0.0,
    match_type: 'copyseeker_page_match',
    confidence_classification: 'low_similarity',
    evidence_json: { confidence_applicable: false },
  };

  assert.equal(isUnscoredSourceProvider('', cand, null), true);
  const display = formatPrimaryMatchDisplay(cand, '', null);
  assert.equal(display.showScore, false);
  assert.equal(display.scoreLabel, null);
});

test('Google Vision and TinEye preserve existing percentage score display', () => {
  const visionCand = {
    rank: 1,
    similarity_score: 0.94,
    match_type: 'full_matching_image',
    confidence_classification: 'high_confidence',
    evidence_json: { corroborated_in_top_level_matches: true },
  };
  const visionJob = {
    search_provider: 'google_vision',
    raw_evidence_json: { confidence_threshold_applied: true },
  };

  assert.equal(isUnscoredSourceProvider('google_vision', visionCand, visionJob), false);
  const visionDisplay = formatPrimaryMatchDisplay(visionCand, 'google_vision', visionJob);
  assert.equal(visionDisplay.showScore, true);
  assert.equal(visionDisplay.scoreLabel, '94/100');
  assert.equal(visionDisplay.matchTypeLabel, 'full matching image');
  assert.equal(
    formatAuditCandidateHeader(visionCand, 'google_vision', visionJob),
    '#1 [high_confidence] (0.94)',
  );

  const tineyeCand = {
    rank: 1,
    similarity_score: 0.975,
    match_type: 'exact_match',
    confidence_classification: 'high_confidence',
    evidence_json: { domain: 'pexels.com' },
  };
  const tineyeJob = {
    search_provider: 'tineye',
    raw_evidence_json: {},
  };

  assert.equal(isUnscoredSourceProvider('tineye', tineyeCand, tineyeJob), false);
  const tineyeDisplay = formatPrimaryMatchDisplay(tineyeCand, 'tineye', tineyeJob);
  assert.equal(tineyeDisplay.showScore, true);
  assert.equal(tineyeDisplay.scoreLabel, '98/100');
  assert.equal(
    formatAuditCandidateHeader(tineyeCand, 'tineye', tineyeJob),
    '#1 [high_confidence] (0.975)',
  );
});

test('missing provider fallback hint is provider-aware and never exposes secrets', () => {
  const csHint = getMissingProviderFallbackHint('copyseeker');
  assert.ok(csHint.includes('COPYSEEKER_API_KEY'));
  assert.ok(!csHint.includes('GOOGLE_VISION_API_KEY'));
  assert.ok(!csHint.includes('TINEYE_API_KEY'));

  const gvHint = getMissingProviderFallbackHint('google_vision');
  assert.ok(gvHint.includes('GOOGLE_VISION_API_KEY'));
  assert.ok(!gvHint.includes('COPYSEEKER_API_KEY'));

  const teHint = getMissingProviderFallbackHint('tineye');
  assert.ok(teHint.includes('TINEYE_API_KEY'));
  assert.ok(!teHint.includes('GOOGLE_VISION_API_KEY'));

  const genericHint = getMissingProviderFallbackHint('none');
  assert.ok(genericHint.includes('COPYSEEKER_API_KEY'));
  assert.ok(genericHint.includes('REVERSE_IMAGE_SEARCH_PROVIDER'));
});
