import base64
from pathlib import Path
import time
from typing import Any

import httpx

from app.core.config import Settings, get_settings
from app.processing.image_source_discovery.base import (
    ProviderCallStatus,
    ProviderCandidate,
    ProviderSearchResult,
    ReverseImageSearchProvider,
)
from app.processing.image_source_discovery.rate_limiter import RateLimiter


class GoogleVisionWebDetectionProvider(ReverseImageSearchProvider):
    """
    Production reverse-image search adapter using Google Cloud Vision API `WEB_DETECTION`.

    Why Google Cloud Vision Web Detection:
    - Official, documented REST API accepting direct base64 image uploads (no need to
      expose private competition submission images on a public URL).
    - Returns source pages (`pagesWithMatchingImages`) alongside full/partial matching
      image URLs and page titles.
    - Authenticated via `GOOGLE_VISION_API_KEY` passed in the `X-Goog-Api-Key` HTTP header
      (never exposed to frontend or logged in URLs).
    """

    provider_name = "google_vision"

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        http_client: httpx.Client | None = None,
        rate_limiter: RateLimiter | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self._http_client = http_client
        self._rate_limiter = rate_limiter or RateLimiter(
            self.settings.reverse_image_search_rate_limit_rps
        )

    def is_configured(self) -> tuple[bool, str]:
        if self.settings.google_vision_api_key and self.settings.google_vision_api_key.strip():
            return True, "Google Cloud Vision API (WEB_DETECTION) configured."
        return (
            False,
            "Google Cloud Vision API key is not configured. Set GOOGLE_VISION_API_KEY in .env "
            "to enable live reverse-image source discovery.",
        )

    def search_image(
        self,
        image_path: Path,
        *,
        mime_type: str | None = None,
    ) -> ProviderSearchResult:
        configured, msg = self.is_configured()
        if not configured:
            return ProviderSearchResult(
                provider_name=self.provider_name,
                status=ProviderCallStatus.NOT_CONFIGURED,
                error_code="missing_api_credentials",
                error_message=msg,
            )

        try:
            encoded = base64.b64encode(image_path.read_bytes()).decode("ascii")
        except OSError as exc:
            return ProviderSearchResult(
                provider_name=self.provider_name,
                status=ProviderCallStatus.ERROR,
                error_code="image_read_error",
                error_message=f"Could not read extracted image for search: {exc}",
            )

        payload = {
            "requests": [
                {
                    "image": {"content": encoded},
                    "features": [{"type": "WEB_DETECTION", "maxResults": 15}],
                }
            ]
        }
        headers = {
            "Content-Type": "application/json",
            "X-Goog-Api-Key": self.settings.google_vision_api_key.strip(),  # type: ignore[union-attr]
        }

        max_retries = self.settings.reverse_image_search_max_retries
        timeout = self.settings.reverse_image_search_timeout_seconds

        last_result: ProviderSearchResult | None = None
        for attempt in range(max_retries + 1):
            self._rate_limiter.acquire()
            try:
                if self._http_client is not None:
                    resp = self._http_client.post(
                        self.settings.google_vision_endpoint,
                        json=payload,
                        headers=headers,
                        timeout=timeout,
                    )
                else:
                    with httpx.Client(timeout=timeout) as client:
                        resp = client.post(
                            self.settings.google_vision_endpoint,
                            json=payload,
                            headers=headers,
                        )
            except httpx.TimeoutException:
                last_result = ProviderSearchResult(
                    provider_name=self.provider_name,
                    status=ProviderCallStatus.TIMEOUT,
                    error_code="provider_timeout",
                    error_message=(
                        f"Google Vision API request timed out after {timeout}s "
                        f"(attempt {attempt + 1}/{max_retries + 1})."
                    ),
                )
                if attempt < max_retries:
                    time.sleep(min(0.5 * (2**attempt), 4.0))
                    continue
                return last_result
            except httpx.HTTPError as exc:
                last_result = ProviderSearchResult(
                    provider_name=self.provider_name,
                    status=ProviderCallStatus.UNAVAILABLE,
                    error_code="provider_network_error",
                    error_message=f"Google Vision API connection error: {exc.__class__.__name__}",
                )
                if attempt < max_retries:
                    time.sleep(min(0.5 * (2**attempt), 4.0))
                    continue
                return last_result

            if resp.status_code == 429:
                last_result = ProviderSearchResult(
                    provider_name=self.provider_name,
                    status=ProviderCallStatus.RATE_LIMITED,
                    error_code="provider_rate_limited",
                    error_message="Google Vision API rate limit exceeded (HTTP 429).",
                )
                if attempt < max_retries:
                    time.sleep(min(0.5 * (2**attempt), 4.0))
                    continue
                return last_result

            if resp.status_code in (401, 403):
                return ProviderSearchResult(
                    provider_name=self.provider_name,
                    status=ProviderCallStatus.ERROR,
                    error_code="provider_auth_error",
                    error_message=(
                        f"Google Vision API rejected credentials (HTTP {resp.status_code}). "
                        "Verify GOOGLE_VISION_API_KEY and Vision API enablement."
                    ),
                )

            if resp.status_code >= 500:
                last_result = ProviderSearchResult(
                    provider_name=self.provider_name,
                    status=ProviderCallStatus.UNAVAILABLE,
                    error_code=f"provider_http_{resp.status_code}",
                    error_message=f"Google Vision API temporarily unavailable (HTTP {resp.status_code}).",
                )
                if attempt < max_retries:
                    time.sleep(min(0.5 * (2**attempt), 4.0))
                    continue
                return last_result

            if resp.status_code >= 400:
                return ProviderSearchResult(
                    provider_name=self.provider_name,
                    status=ProviderCallStatus.ERROR,
                    error_code=f"provider_http_{resp.status_code}",
                    error_message=f"Google Vision API returned HTTP {resp.status_code}.",
                )

            return self._parse_response(resp)

        return last_result or ProviderSearchResult(
            provider_name=self.provider_name,
            status=ProviderCallStatus.ERROR,
            error_code="provider_unknown_failure",
            error_message="Reverse image search failed after retries.",
        )

    def _parse_response(self, resp: httpx.Response) -> ProviderSearchResult:
        try:
            body: Any = resp.json()
        except Exception as exc:
            return ProviderSearchResult(
                provider_name=self.provider_name,
                status=ProviderCallStatus.MALFORMED_RESPONSE,
                error_code="malformed_provider_response",
                error_message=f"Google Vision API returned invalid JSON: {exc}",
            )

        if not isinstance(body, dict) or not isinstance(body.get("responses"), list) or not body["responses"]:
            return ProviderSearchResult(
                provider_name=self.provider_name,
                status=ProviderCallStatus.MALFORMED_RESPONSE,
                error_code="malformed_provider_response",
                error_message="Google Vision API response missing 'responses' list.",
            )

        first = body["responses"][0]
        if not isinstance(first, dict):
            return ProviderSearchResult(
                provider_name=self.provider_name,
                status=ProviderCallStatus.MALFORMED_RESPONSE,
                error_code="malformed_provider_response",
                error_message="Google Vision API response entry is not an object.",
            )

        if "error" in first and isinstance(first["error"], dict):
            err_msg = str(first["error"].get("message") or "Vision API reported an error.")
            return ProviderSearchResult(
                provider_name=self.provider_name,
                status=ProviderCallStatus.ERROR,
                error_code=f"vision_error_{first['error'].get('code', 'unknown')}",
                error_message=err_msg,
            )

        web = first.get("webDetection")
        if web is None:
            return ProviderSearchResult(
                provider_name=self.provider_name,
                status=ProviderCallStatus.OK,
                candidates=[],
                raw_metadata={"web_detection_empty": True},
            )
        if not isinstance(web, dict):
            return ProviderSearchResult(
                provider_name=self.provider_name,
                status=ProviderCallStatus.MALFORMED_RESPONSE,
                error_code="malformed_provider_response",
                error_message="Google Vision API 'webDetection' field is malformed.",
            )

        top_full_urls: set[str] = {
            str(item["url"])
            for item in (web.get("fullMatchingImages") or [])
            if isinstance(item, dict) and item.get("url")
        }
        top_partial_urls: set[str] = {
            str(item["url"])
            for item in (web.get("partialMatchingImages") or [])
            if isinstance(item, dict) and item.get("url")
        }

        candidates: list[ProviderCandidate] = []
        rank_counter = 0

        # 1. Pages with matching images (highest value: provides source page URL + matched image URL)
        for page in web.get("pagesWithMatchingImages") or []:
            if not isinstance(page, dict) or not page.get("url"):
                continue
            rank_counter += 1
            page_url = str(page["url"])
            page_title = str(page["pageTitle"]) if page.get("pageTitle") else None
            full_imgs = [
                str(i["url"])
                for i in (page.get("fullMatchingImages") or [])
                if isinstance(i, dict) and i.get("url")
            ]
            partial_imgs = [
                str(i["url"])
                for i in (page.get("partialMatchingImages") or [])
                if isinstance(i, dict) and i.get("url")
            ]

            if full_imgs:
                match_type = "full_matching_image"
                matched_img = full_imgs[0]
                corroborated = matched_img in top_full_urls
            elif partial_imgs:
                match_type = "partial_matching_image"
                matched_img = partial_imgs[0]
                corroborated = matched_img in top_partial_urls
            else:
                match_type = "page_match_unspecified"
                matched_img = None
                corroborated = False

            raw_score = page.get("score")
            candidates.append(
                ProviderCandidate(
                    source_page_url=page_url,
                    matched_image_url=matched_img,
                    page_title=page_title,
                    match_type=match_type,
                    raw_provider_score=float(raw_score) if isinstance(raw_score, (int, float)) else None,
                    provider_rank=rank_counter,
                    evidence={
                        "signal_source": "pagesWithMatchingImages",
                        "full_match_count_on_page": len(full_imgs),
                        "partial_match_count_on_page": len(partial_imgs),
                        "corroborated_in_top_level_matches": corroborated,
                    },
                )
            )

        # 2. Direct fullMatchingImages (if not already linked via pagesWithMatchingImages)
        seen_img_urls = {c.matched_image_url for c in candidates if c.matched_image_url}
        for item in web.get("fullMatchingImages") or []:
            if not isinstance(item, dict) or not item.get("url"):
                continue
            url = str(item["url"])
            if url in seen_img_urls:
                continue
            rank_counter += 1
            raw_score = item.get("score")
            candidates.append(
                ProviderCandidate(
                    source_page_url=url,
                    matched_image_url=url,
                    page_title=None,
                    match_type="full_matching_image_direct",
                    raw_provider_score=float(raw_score) if isinstance(raw_score, (int, float)) else None,
                    provider_rank=rank_counter,
                    evidence={"signal_source": "fullMatchingImages"},
                )
            )
            seen_img_urls.add(url)

        # 3. Direct partialMatchingImages
        for item in web.get("partialMatchingImages") or []:
            if not isinstance(item, dict) or not item.get("url"):
                continue
            url = str(item["url"])
            if url in seen_img_urls:
                continue
            rank_counter += 1
            raw_score = item.get("score")
            candidates.append(
                ProviderCandidate(
                    source_page_url=url,
                    matched_image_url=url,
                    page_title=None,
                    match_type="partial_matching_image",
                    raw_provider_score=float(raw_score) if isinstance(raw_score, (int, float)) else None,
                    provider_rank=rank_counter,
                    evidence={"signal_source": "partialMatchingImages"},
                )
            )
            seen_img_urls.add(url)

        # 4. Visually similar images (explicitly low-confidence audit evidence only)
        for item in web.get("visuallySimilarImages") or []:
            if not isinstance(item, dict) or not item.get("url"):
                continue
            url = str(item["url"])
            if url in seen_img_urls:
                continue
            rank_counter += 1
            raw_score = item.get("score")
            candidates.append(
                ProviderCandidate(
                    source_page_url=url,
                    matched_image_url=url,
                    page_title=None,
                    match_type="visually_similar_image",
                    raw_provider_score=float(raw_score) if isinstance(raw_score, (int, float)) else None,
                    provider_rank=rank_counter,
                    evidence={"signal_source": "visuallySimilarImages"},
                )
            )

        best_guess_labels = [
            str(lbl["label"])
            for lbl in (web.get("bestGuessLabels") or [])
            if isinstance(lbl, dict) and lbl.get("label")
        ]

        return ProviderSearchResult(
            provider_name=self.provider_name,
            status=ProviderCallStatus.OK,
            candidates=candidates,
            raw_metadata={
                "best_guess_labels": best_guess_labels[:5],
                "pages_with_matching_images_count": len(web.get("pagesWithMatchingImages") or []),
                "full_matching_images_count": len(top_full_urls),
                "partial_matching_images_count": len(top_partial_urls),
            },
        )
