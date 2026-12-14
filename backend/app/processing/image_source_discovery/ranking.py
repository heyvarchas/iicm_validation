from dataclasses import dataclass, field
from typing import Any

from app.models.stage2 import ConfidenceClassification
from app.processing.image_source_discovery.base import ProviderCandidate
from app.processing.image_source_discovery.url_validator import validate_candidate_url


@dataclass
class RankedCandidate:
    """Evaluated candidate with transparent similarity/reliability scoring (not a probability)."""

    rank: int
    is_primary_result: bool
    source_page_url: str
    matched_image_url: str | None
    page_title: str | None
    domain: str | None
    match_type: str
    raw_provider_score: float | None
    similarity_score: float | None
    score_explanation: str
    confidence_classification: ConfidenceClassification
    meets_threshold: bool
    url_validated: bool
    url_validation_note: str
    evidence: dict[str, Any] = field(default_factory=dict)


def _compute_reliability_score(
    provider_name: str,
    cand: ProviderCandidate,
    *,
    matched_image_url_valid: bool,
) -> tuple[float, str, bool]:
    """
    Calculate a transparent, deterministic composite similarity/reliability score in [0.0, 1.0].

    IMPORTANT:
    - This is explicitly a heuristic similarity/reliability score derived from verifiable
      provider match signals — NOT a calibrated statistical probability.
    - Returns (score, explanation, eligible_for_high_confidence).
    """
    mtype = (cand.match_type or "unknown").lower()
    reasons: list[str] = []

    if provider_name == "tineye":
        # TinEye supplies a 0..100 match score; normalize to 0..1
        if cand.raw_provider_score is not None:
            raw_norm = max(0.0, min(cand.raw_provider_score / 100.0, 1.0))
            score = raw_norm
            reasons.append(f"TinEye raw match score {cand.raw_provider_score:.1f}/100 -> {raw_norm:.2f}")
            if matched_image_url_valid and mtype == "exact_match":
                score = min(score + 0.03, 0.98)
                reasons.append("+0.03 verified backlink with matched image URL")
            eligible = mtype in ("exact_match", "exact_match_direct")
            return round(score, 4), "; ".join(reasons), eligible
        return 0.50, "TinEye candidate missing numeric match score; downgraded to low reliability.", False

    # Google Cloud Vision WEB_DETECTION and generic structured providers
    if mtype == "full_matching_image":
        score = 0.90
        reasons.append("Provider reported full-image match on source page (base 0.90)")
        if cand.evidence.get("corroborated_in_top_level_matches"):
            score += 0.04
            reasons.append("+0.04 corroborated in top-level fullMatchingImages")
        if cand.page_title:
            score += 0.02
            reasons.append("+0.02 source page title present")
        if matched_image_url_valid:
            score += 0.01
            reasons.append("+0.01 validated matched image URL")
        return round(min(score, 0.97), 4), "; ".join(reasons), True

    if mtype == "full_matching_image_direct":
        score = 0.86
        reasons.append("Provider reported direct full-matching image URL without host page (base 0.86)")
        if cand.raw_provider_score is not None and cand.raw_provider_score > 0:
            reasons.append(f"provider raw score={cand.raw_provider_score:.2f} (uncalibrated)")
        return round(score, 4), "; ".join(reasons), True

    if mtype == "exact_match":
        score = (
            max(0.0, min(cand.raw_provider_score, 1.0))
            if cand.raw_provider_score is not None and cand.raw_provider_score <= 1.0
            else (
                max(0.0, min(cand.raw_provider_score / 100.0, 1.0))
                if cand.raw_provider_score is not None
                else 0.90
            )
        )
        reasons.append(f"Provider exact-match signal -> similarity/reliability score {score:.2f}")
        return round(score, 4), "; ".join(reasons), True

    if mtype == "partial_matching_image":
        score = 0.72
        reasons.append(
            "Provider reported partial/cropped image match (base 0.72; below default high-confidence threshold)"
        )
        if cand.evidence.get("corroborated_in_top_level_matches"):
            score += 0.04
            reasons.append("+0.04 corroborated in top-level partialMatchingImages")
        return round(min(score, 0.80), 4), "; ".join(reasons), False

    if mtype == "page_match_unspecified":
        score = 0.65
        reasons.append("Page listed without explicit full/partial image match details (base 0.65)")
        return score, "; ".join(reasons), False

    if mtype == "visually_similar_image":
        score = 0.45
        reasons.append(
            "Provider reported only visual similarity, not an identical underlying image (capped at 0.45; never marked high-confidence)"
        )
        return score, "; ".join(reasons), False

    # Fallback unknown match type
    if cand.raw_provider_score is not None:
        norm = cand.raw_provider_score if cand.raw_provider_score <= 1.0 else cand.raw_provider_score / 100.0
        norm = round(max(0.0, min(norm, 0.75)), 4)
        return norm, f"Unclassified match type '{mtype}' with provider score {cand.raw_provider_score} (capped at 0.75)", False

    return 0.40, f"Unclassified match type '{mtype}' with no verifiable match strength.", False


def rank_and_filter_candidates(
    *,
    provider_name: str,
    raw_candidates: list[ProviderCandidate],
    high_confidence_threshold: float = 0.85,
    max_primary_matches: int = 2,
    verify_live_urls: bool = False,
) -> tuple[list[RankedCandidate], list[dict[str, Any]]]:
    """
    Validate candidate URLs, deduplicate identical source URLs, compute transparent
    similarity/reliability scores, classify against `high_confidence_threshold`,
    and select at most `max_primary_matches` (default 2) high-confidence primary results.

    Returns (ranked_candidates, rejected_invalid_url_notes).
    """
    scored: list[RankedCandidate] = []
    rejected_notes: list[dict[str, Any]] = []
    seen_page_urls: set[str] = set()

    if provider_name == "copyseeker":
        # Copyseeker MVP path:
        # - Validate URLs strictly and deduplicate identical source page URLs.
        # - Preserve Copyseeker's exact original result ordering (no application-side re-ranking).
        # - Do NOT calculate, assign, infer, or require a confidence score.
        # - Do NOT apply the 0.85 confidence threshold.
        # - Select at most `max_primary_matches` (default 2) valid results in original order.
        for cand in raw_candidates:
            page_val = validate_candidate_url(cand.source_page_url, verify_live=verify_live_urls)
            if not page_val.is_valid or not page_val.normalized_url:
                rejected_notes.append(
                    {
                        "raw_url": cand.source_page_url,
                        "reason": page_val.note,
                        "match_type": cand.match_type,
                    }
                )
                continue

            dedup_key = page_val.normalized_url.lower().rstrip("/")
            if dedup_key in seen_page_urls:
                continue
            seen_page_urls.add(dedup_key)

            matched_img_url: str | None = None
            if cand.matched_image_url:
                img_val = validate_candidate_url(cand.matched_image_url, verify_live=False)
                if img_val.is_valid and img_val.normalized_url:
                    matched_img_url = img_val.normalized_url

            rank_pos = len(scored) + 1
            scored.append(
                RankedCandidate(
                    rank=rank_pos,
                    is_primary_result=rank_pos <= max_primary_matches,
                    source_page_url=page_val.normalized_url,
                    matched_image_url=matched_img_url,
                    page_title=cand.page_title,
                    domain=page_val.domain,
                    match_type=cand.match_type,
                    raw_provider_score=None,
                    similarity_score=None,
                    score_explanation=(
                        "Copyseeker does not supply a confidence score; valid result preserved "
                        "in original provider order without confidence scoring, threshold gating, "
                        "or application-side re-ranking."
                    ),
                    confidence_classification=ConfidenceClassification.PROVIDER_MATCH,
                    meets_threshold=True,
                    url_validated=True,
                    url_validation_note=page_val.note,
                    evidence={
                        **cand.evidence,
                        "provider_rank": cand.provider_rank,
                        "confidence_applicable": False,
                        "confidence_threshold_applied": False,
                        "ordering_preserved": "provider_original_order",
                    },
                )
            )
        return scored, rejected_notes

    for cand in raw_candidates:
        page_val = validate_candidate_url(cand.source_page_url, verify_live=verify_live_urls)
        if not page_val.is_valid or not page_val.normalized_url:
            rejected_notes.append(
                {
                    "raw_url": cand.source_page_url,
                    "reason": page_val.note,
                    "match_type": cand.match_type,
                }
            )
            continue

        dedup_key = page_val.normalized_url.lower().rstrip("/")
        if dedup_key in seen_page_urls:
            continue
        seen_page_urls.add(dedup_key)

        matched_img_url: str | None = None
        matched_img_valid = False
        if cand.matched_image_url:
            img_val = validate_candidate_url(cand.matched_image_url, verify_live=False)
            if img_val.is_valid and img_val.normalized_url:
                matched_img_url = img_val.normalized_url
                matched_img_valid = True

        score, explanation, eligible = _compute_reliability_score(
            provider_name,
            cand,
            matched_image_url_valid=matched_img_valid,
        )

        meets = bool(eligible and score >= high_confidence_threshold)
        if meets:
            classification = ConfidenceClassification.HIGH_CONFIDENCE
        elif score >= 0.60:
            classification = ConfidenceClassification.MODERATE_SIMILARITY
        else:
            classification = ConfidenceClassification.LOW_SIMILARITY

        scored.append(
            RankedCandidate(
                rank=0,
                is_primary_result=False,
                source_page_url=page_val.normalized_url,
                matched_image_url=matched_img_url,
                page_title=cand.page_title,
                domain=page_val.domain,
                match_type=cand.match_type,
                raw_provider_score=cand.raw_provider_score,
                similarity_score=score,
                score_explanation=explanation,
                confidence_classification=classification,
                meets_threshold=meets,
                url_validated=True,
                url_validation_note=page_val.note,
                evidence={
                    **cand.evidence,
                    "provider_rank": cand.provider_rank,
                    "score_interpretation": "composite_similarity_reliability_score_not_calibrated_probability",
                },
            )
        )

    # Sort deterministically: high-confidence first, then highest similarity score,
    # then presence of validated matched image preview, then provider rank.
    scored.sort(
        key=lambda c: (
            0 if c.meets_threshold else 1,
            -c.similarity_score,
            0 if c.matched_image_url else 1,
            int(c.evidence.get("provider_rank", 9999)),
        )
    )

    primary_selected = 0
    for idx, item in enumerate(scored, start=1):
        item.rank = idx
        if item.meets_threshold and primary_selected < max_primary_matches:
            item.is_primary_result = True
            primary_selected += 1

    return scored, rejected_notes
