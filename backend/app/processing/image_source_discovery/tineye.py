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


class TinEyeReverseImageProvider(ReverseImageSearchProvider):
    """
    Production reverse-image search adapter for the TinEye Commercial REST API.

    Accepts direct multipart image uploads (`image_upload`) authenticated with `x-api-key`
    (`TINEYE_API_KEY`) and returns exact/resolution-variant matches with source backlinks
    and match scores (0-100).
    """

    provider_name = "tineye"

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
        if self.settings.tineye_api_key and self.settings.tineye_api_key.strip():
            return True, "TinEye Commercial REST API configured."
        return (
            False,
            "TinEye API key is not configured. Set TINEYE_API_KEY in .env "
            "to enable live reverse-image source discovery via TinEye.",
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
            img_bytes = image_path.read_bytes()
        except OSError as exc:
            return ProviderSearchResult(
                provider_name=self.provider_name,
                status=ProviderCallStatus.ERROR,
                error_code="image_read_error",
                error_message=f"Could not read extracted image for TinEye search: {exc}",
            )

        headers = {"x-api-key": self.settings.tineye_api_key.strip()}  # type: ignore[union-attr]
        files = {"image_upload": (image_path.name, img_bytes, mime_type or "application/octet-stream")}
        data = {"limit": "15", "sort": "score", "order": "desc"}

        max_retries = self.settings.reverse_image_search_max_retries
        timeout = self.settings.reverse_image_search_timeout_seconds

        last_result: ProviderSearchResult | None = None
        for attempt in range(max_retries + 1):
            self._rate_limiter.acquire()
            try:
                if self._http_client is not None:
                    resp = self._http_client.post(
                        self.settings.tineye_endpoint,
                        headers=headers,
                        files=files,
                        data=data,
                        timeout=timeout,
                    )
                else:
                    with httpx.Client(timeout=timeout) as client:
                        resp = client.post(
                            self.settings.tineye_endpoint,
                            headers=headers,
                            files=files,
                            data=data,
                        )
            except httpx.TimeoutException:
                last_result = ProviderSearchResult(
                    provider_name=self.provider_name,
                    status=ProviderCallStatus.TIMEOUT,
                    error_code="provider_timeout",
                    error_message=f"TinEye API request timed out after {timeout}s.",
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
                    error_message=f"TinEye API connection error: {exc.__class__.__name__}",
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
                    error_message="TinEye API rate limit exceeded (HTTP 429).",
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
                    error_message=f"TinEye API rejected credentials (HTTP {resp.status_code}).",
                )

            if resp.status_code >= 500:
                last_result = ProviderSearchResult(
                    provider_name=self.provider_name,
                    status=ProviderCallStatus.UNAVAILABLE,
                    error_code=f"provider_http_{resp.status_code}",
                    error_message=f"TinEye API temporarily unavailable (HTTP {resp.status_code}).",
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
                    error_message=f"TinEye API returned HTTP {resp.status_code}.",
                )

            return self._parse_response(resp)

        return last_result or ProviderSearchResult(
            provider_name=self.provider_name,
            status=ProviderCallStatus.ERROR,
            error_code="provider_unknown_failure",
            error_message="TinEye search failed after retries.",
        )

    def _parse_response(self, resp: httpx.Response) -> ProviderSearchResult:
        try:
            body: Any = resp.json()
        except Exception as exc:
            return ProviderSearchResult(
                provider_name=self.provider_name,
                status=ProviderCallStatus.MALFORMED_RESPONSE,
                error_code="malformed_provider_response",
                error_message=f"TinEye API returned invalid JSON: {exc}",
            )

        if not isinstance(body, dict) or not isinstance(body.get("results"), dict):
            return ProviderSearchResult(
                provider_name=self.provider_name,
                status=ProviderCallStatus.MALFORMED_RESPONSE,
                error_code="malformed_provider_response",
                error_message="TinEye API response missing 'results' object.",
            )

        matches = body["results"].get("matches")
        if matches is None:
            matches = []
        if not isinstance(matches, list):
            return ProviderSearchResult(
                provider_name=self.provider_name,
                status=ProviderCallStatus.MALFORMED_RESPONSE,
                error_code="malformed_provider_response",
                error_message="TinEye API 'results.matches' is not a list.",
            )

        candidates: list[ProviderCandidate] = []
        rank_counter = 0

        for match in matches:
            if not isinstance(match, dict):
                continue
            raw_score = match.get("score")
            score_float = float(raw_score) if isinstance(raw_score, (int, float)) else None
            backlinks = match.get("backlinks") or []
            matched_image_fallback = match.get("image_url")

            if isinstance(backlinks, list) and backlinks:
                for bl in backlinks[:2]:
                    if not isinstance(bl, dict):
                        continue
                    source_page = bl.get("backlink") or bl.get("url")
                    if not source_page:
                        continue
                    rank_counter += 1
                    candidates.append(
                        ProviderCandidate(
                            source_page_url=str(source_page),
                            matched_image_url=str(bl.get("url") or matched_image_fallback or "") or None,
                            page_title=None,
                            match_type="exact_match",
                            raw_provider_score=score_float,
                            provider_rank=rank_counter,
                            evidence={
                                "signal_source": "tineye_match",
                                "crawl_date": bl.get("crawl_date"),
                                "matched_width": match.get("width"),
                                "matched_height": match.get("height"),
                                "domain": match.get("domain"),
                            },
                        )
                    )
            elif matched_image_fallback:
                rank_counter += 1
                candidates.append(
                    ProviderCandidate(
                        source_page_url=str(matched_image_fallback),
                        matched_image_url=str(matched_image_fallback),
                        page_title=None,
                        match_type="exact_match_direct",
                        raw_provider_score=score_float,
                        provider_rank=rank_counter,
                        evidence={
                            "signal_source": "tineye_match_direct",
                            "matched_width": match.get("width"),
                            "matched_height": match.get("height"),
                            "domain": match.get("domain"),
                        },
                    )
                )

        return ProviderSearchResult(
            provider_name=self.provider_name,
            status=ProviderCallStatus.OK,
            candidates=candidates,
            raw_metadata={"total_results": body.get("stats", {}).get("total_results")},
        )
