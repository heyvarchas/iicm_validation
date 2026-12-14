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
from app.processing.image_source_discovery.url_validator import validate_candidate_url

COPYSEEKER_MAX_IMAGE_BYTES = 20 * 1024 * 1024  # Documented 20 MB POST body limit
COPYSEEKER_UNRANKED_SITE_RANK = 1_000_001  # Documented sentinel rank for unranked sites
_MAX_PAGE_TITLE_LEN = 512
_MAX_RETRY_AFTER_SLEEP_SECONDS = 60.0

_MIME_ALIASES: dict[str, str] = {
    "image/jpg": "image/jpeg",
    "image/pjpeg": "image/jpeg",
    "image/x-png": "image/png",
    "image/x-ms-bmp": "image/bmp",
}

_EXT_TO_MIME: dict[str, str] = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".bmp": "image/bmp",
    ".tif": "image/tiff",
    ".tiff": "image/tiff",
}


def _detect_mime_from_bytes(img_bytes: bytes) -> str | None:
    if img_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if img_bytes.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if len(img_bytes) >= 12 and img_bytes[:4] == b"RIFF" and img_bytes[8:12] == b"WEBP":
        return "image/webp"
    if img_bytes.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if img_bytes.startswith(b"BM"):
        return "image/bmp"
    if img_bytes.startswith((b"II*\x00", b"MM\x00*")):
        return "image/tiff"
    return None


def _resolve_content_type(
    image_path: Path,
    img_bytes: bytes,
    mime_type: str | None,
) -> str:
    detected = _detect_mime_from_bytes(img_bytes)
    if detected:
        return detected

    if mime_type:
        cleaned = mime_type.split(";", 1)[0].strip().lower()
        if cleaned:
            return _MIME_ALIASES.get(cleaned, cleaned)

    suffix_mime = _EXT_TO_MIME.get(image_path.suffix.lower())
    if suffix_mime:
        return suffix_mime

    return "application/octet-stream"


def _parse_retry_after(raw_header: str | None) -> float | None:
    if not raw_header:
        return None
    try:
        seconds = float(raw_header.strip())
    except ValueError:
        return None
    return seconds if seconds >= 0 else None


def _redact_secret(text: str | None, secret: str) -> str | None:
    if not text:
        return text
    if secret and secret in text:
        return text.replace(secret, "[REDACTED]")
    return text


def _extract_error_info(resp: httpx.Response, *, secret: str) -> tuple[str | None, str | None]:
    """
    Extract Copyseeker's structured JSON error code/message if present.
    Documented error codes:
      - INVALID_API_KEY (401)
      - PLAN_REQUIRED (403)
      - QUOTA_EXHAUSTED (403)
      - RATE_LIMITED (429)
      - INVALID_IMAGE (400)
    """
    try:
        payload: Any = resp.json()
    except Exception:
        return None, None

    if not isinstance(payload, dict):
        return None, None

    code: str | None = None
    message: str | None = None

    err_field = payload.get("error")
    if isinstance(err_field, dict):
        raw_code = err_field.get("code") or err_field.get("errorCode") or err_field.get("error")
        raw_msg = err_field.get("message") or err_field.get("detail")
        if isinstance(raw_code, str) and raw_code.strip():
            code = raw_code.strip().upper()
        if isinstance(raw_msg, str) and raw_msg.strip():
            message = raw_msg.strip()
    else:
        for key in ("code", "errorCode", "error_code", "error"):
            val = payload.get(key)
            if isinstance(val, str) and val.strip():
                candidate = val.strip()
                if candidate.replace("_", "").isalnum() and candidate.upper() == candidate:
                    code = candidate
                    break
                if code is None:
                    code = candidate.upper()
                    break
        for key in ("message", "detail", "description"):
            val = payload.get(key)
            if isinstance(val, str) and val.strip():
                message = val.strip()
                break

    return _redact_secret(code, secret), _redact_secret(message, secret)


class CopyseekerReverseImageProvider(ReverseImageSearchProvider):
    """
    Production reverse-image search adapter for the Copyseeker Reverse Image Search API.

    Official documentation: https://copyseeker.net/how-to/reverse-image-search-api

    Key integration properties:
    - Authenticates with `COPYSEEKER_API_KEY` passed in the `X-API-Key` HTTP header
      (never logged, never exposed to frontend or error outputs).
    - Uploads image bytes directly via HTTP POST request body (up to 20 MB), keeping
      private competition submission images off public URLs.
    - Parses `pages[].url`, `pages[].title`, `pages[].matchingImages`, and `pages[].rank`.
    - Keeps `raw_provider_score=None` because Copyseeker does not return match confidence
      scores; `pages[].rank` is preserved separately as site popularity ranking metadata.
    """

    provider_name = "copyseeker"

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
        if self.settings.copyseeker_api_key and self.settings.copyseeker_api_key.strip():
            return True, "Copyseeker Reverse Image Search API configured."
        return (
            False,
            "Copyseeker API key is not configured. Set COPYSEEKER_API_KEY in .env "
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
            img_bytes = image_path.read_bytes()
        except OSError as exc:
            return ProviderSearchResult(
                provider_name=self.provider_name,
                status=ProviderCallStatus.ERROR,
                error_code="image_read_error",
                error_message=f"Could not read extracted image for Copyseeker search: {exc}",
            )

        if not img_bytes:
            return ProviderSearchResult(
                provider_name=self.provider_name,
                status=ProviderCallStatus.ERROR,
                error_code="invalid_image",
                error_message="Extracted image is empty and cannot be submitted to Copyseeker.",
                raw_metadata={"reason": "empty_image"},
            )

        if len(img_bytes) > COPYSEEKER_MAX_IMAGE_BYTES:
            return ProviderSearchResult(
                provider_name=self.provider_name,
                status=ProviderCallStatus.ERROR,
                error_code="invalid_image",
                error_message=(
                    f"Extracted image ({len(img_bytes)} bytes) exceeds Copyseeker's "
                    f"20 MB direct upload limit ({COPYSEEKER_MAX_IMAGE_BYTES} bytes)."
                ),
                raw_metadata={
                    "reason": "image_too_large",
                    "size_bytes": len(img_bytes),
                    "max_bytes": COPYSEEKER_MAX_IMAGE_BYTES,
                },
            )

        api_key = self.settings.copyseeker_api_key.strip()  # type: ignore[union-attr]
        content_type = _resolve_content_type(image_path, img_bytes, mime_type)
        headers = {
            "X-API-Key": api_key,
            "Content-Type": content_type,
            "Accept": "application/json",
        }

        max_retries = self.settings.reverse_image_search_max_retries
        timeout = self.settings.reverse_image_search_timeout_seconds

        last_result: ProviderSearchResult | None = None
        for attempt in range(max_retries + 1):
            self._rate_limiter.acquire()
            try:
                if self._http_client is not None:
                    resp = self._http_client.post(
                        self.settings.copyseeker_endpoint,
                        content=img_bytes,
                        headers=headers,
                        timeout=timeout,
                    )
                else:
                    with httpx.Client(timeout=timeout) as client:
                        resp = client.post(
                            self.settings.copyseeker_endpoint,
                            content=img_bytes,
                            headers=headers,
                        )
            except httpx.TimeoutException:
                last_result = ProviderSearchResult(
                    provider_name=self.provider_name,
                    status=ProviderCallStatus.TIMEOUT,
                    error_code="provider_timeout",
                    error_message=(
                        f"Copyseeker API request timed out after {timeout}s "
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
                    error_message=f"Copyseeker API connection error: {exc.__class__.__name__}",
                )
                if attempt < max_retries:
                    time.sleep(min(0.5 * (2**attempt), 4.0))
                    continue
                return last_result

            if resp.status_code == 429:
                err_code, err_detail = _extract_error_info(resp, secret=api_key)
                retry_after = _parse_retry_after(resp.headers.get("Retry-After"))
                retry_note = (
                    f" Retry-After: {retry_after:g}s."
                    if retry_after is not None
                    else ""
                )
                last_result = ProviderSearchResult(
                    provider_name=self.provider_name,
                    status=ProviderCallStatus.RATE_LIMITED,
                    error_code="rate_limited",
                    error_message=(
                        f"Copyseeker API rate limit exceeded (HTTP 429: "
                        f"{err_code or 'RATE_LIMITED'}).{retry_note}"
                    ),
                    raw_metadata={
                        "http_status": 429,
                        "provider_error_code": err_code or "RATE_LIMITED",
                        "provider_error_detail": err_detail,
                        "retry_after_seconds": retry_after,
                    },
                )
                if attempt < max_retries:
                    sleep_for = (
                        min(retry_after, _MAX_RETRY_AFTER_SLEEP_SECONDS)
                        if retry_after is not None
                        else min(0.5 * (2**attempt), 4.0)
                    )
                    if sleep_for > 0:
                        time.sleep(sleep_for)
                    continue
                return last_result

            if resp.status_code == 400:
                err_code, err_detail = _extract_error_info(resp, secret=api_key)
                canonical_code = (
                    "invalid_image"
                    if err_code in (None, "INVALID_IMAGE")
                    else f"copyseeker_{err_code.lower()}"[:64]
                )
                detail_suffix = f" ({err_detail})" if err_detail else ""
                return ProviderSearchResult(
                    provider_name=self.provider_name,
                    status=ProviderCallStatus.ERROR,
                    error_code=canonical_code,
                    error_message=(
                        f"Copyseeker API rejected the image (HTTP 400: "
                        f"{err_code or 'INVALID_IMAGE'}){detail_suffix}."
                    ),
                    raw_metadata={
                        "http_status": 400,
                        "provider_error_code": err_code or "INVALID_IMAGE",
                        "provider_error_detail": err_detail,
                    },
                )

            if resp.status_code == 401:
                err_code, err_detail = _extract_error_info(resp, secret=api_key)
                return ProviderSearchResult(
                    provider_name=self.provider_name,
                    status=ProviderCallStatus.ERROR,
                    error_code="invalid_api_key",
                    error_message=(
                        f"Copyseeker API authentication failed (HTTP 401: "
                        f"{err_code or 'INVALID_API_KEY'}). Verify COPYSEEKER_API_KEY."
                    ),
                    raw_metadata={
                        "http_status": 401,
                        "provider_error_code": err_code or "INVALID_API_KEY",
                        "provider_error_detail": err_detail,
                    },
                )

            if resp.status_code == 403:
                err_code, err_detail = _extract_error_info(resp, secret=api_key)
                if err_code == "QUOTA_EXHAUSTED":
                    return ProviderSearchResult(
                        provider_name=self.provider_name,
                        status=ProviderCallStatus.ERROR,
                        error_code="quota_exhausted",
                        error_message=(
                            "Copyseeker API quota exhausted (HTTP 403: QUOTA_EXHAUSTED). "
                            "Top up credits or wait for next billing cycle."
                        ),
                        raw_metadata={
                            "http_status": 403,
                            "provider_error_code": "QUOTA_EXHAUSTED",
                            "provider_error_detail": err_detail,
                        },
                    )
                if err_code == "PLAN_REQUIRED":
                    return ProviderSearchResult(
                        provider_name=self.provider_name,
                        status=ProviderCallStatus.ERROR,
                        error_code="plan_required",
                        error_message=(
                            "Copyseeker API plan is not active (HTTP 403: PLAN_REQUIRED). "
                            "Renew your Copyseeker plan to restore API access."
                        ),
                        raw_metadata={
                            "http_status": 403,
                            "provider_error_code": "PLAN_REQUIRED",
                            "provider_error_detail": err_detail,
                        },
                    )
                return ProviderSearchResult(
                    provider_name=self.provider_name,
                    status=ProviderCallStatus.ERROR,
                    error_code="provider_auth_error",
                    error_message=(
                        f"Copyseeker API rejected request (HTTP 403"
                        f"{f': {err_code}' if err_code else ''}). "
                        "Verify COPYSEEKER_API_KEY, active plan, and remaining credits."
                    ),
                    raw_metadata={
                        "http_status": 403,
                        "provider_error_code": err_code,
                        "provider_error_detail": err_detail,
                    },
                )

            if resp.status_code >= 500:
                err_code, err_detail = _extract_error_info(resp, secret=api_key)
                last_result = ProviderSearchResult(
                    provider_name=self.provider_name,
                    status=ProviderCallStatus.UNAVAILABLE,
                    error_code=f"provider_http_{resp.status_code}",
                    error_message=(
                        f"Copyseeker API temporarily unavailable (HTTP {resp.status_code})."
                    ),
                    raw_metadata={
                        "http_status": resp.status_code,
                        "provider_error_code": err_code,
                        "provider_error_detail": err_detail,
                    },
                )
                if attempt < max_retries:
                    time.sleep(min(0.5 * (2**attempt), 4.0))
                    continue
                return last_result

            if resp.status_code >= 400:
                err_code, err_detail = _extract_error_info(resp, secret=api_key)
                return ProviderSearchResult(
                    provider_name=self.provider_name,
                    status=ProviderCallStatus.ERROR,
                    error_code=f"provider_http_{resp.status_code}",
                    error_message=f"Copyseeker API returned HTTP {resp.status_code}.",
                    raw_metadata={
                        "http_status": resp.status_code,
                        "provider_error_code": err_code,
                        "provider_error_detail": err_detail,
                    },
                )

            return self._parse_response(resp)

        return last_result or ProviderSearchResult(
            provider_name=self.provider_name,
            status=ProviderCallStatus.ERROR,
            error_code="provider_unknown_failure",
            error_message="Copyseeker reverse image search failed after retries.",
        )

    def _parse_response(self, resp: httpx.Response) -> ProviderSearchResult:
        try:
            body: Any = resp.json()
        except Exception as exc:
            return ProviderSearchResult(
                provider_name=self.provider_name,
                status=ProviderCallStatus.MALFORMED_RESPONSE,
                error_code="malformed_provider_response",
                error_message=f"Copyseeker API returned invalid JSON: {exc}",
            )

        if not isinstance(body, dict) or not isinstance(body.get("pages"), list):
            return ProviderSearchResult(
                provider_name=self.provider_name,
                status=ProviderCallStatus.MALFORMED_RESPONSE,
                error_code="malformed_provider_response",
                error_message="Copyseeker API response missing 'pages' list.",
            )

        pages: list[Any] = body["pages"]
        if not pages:
            return ProviderSearchResult(
                provider_name=self.provider_name,
                status=ProviderCallStatus.OK,
                candidates=[],
                raw_metadata={
                    "pages_returned": 0,
                    "no_match": True,
                },
            )

        candidates: list[ProviderCandidate] = []
        for response_index, page in enumerate(pages, start=1):
            if not isinstance(page, dict):
                continue

            raw_url = page.get("url")
            if not isinstance(raw_url, str) or not raw_url.strip():
                continue
            page_url = raw_url.strip()

            raw_title = page.get("title")
            page_title: str | None = None
            if isinstance(raw_title, str) and raw_title.strip():
                page_title = raw_title.strip()[:_MAX_PAGE_TITLE_LEN]

            raw_matching_images = page.get("matchingImages")
            valid_matching_images: list[str] = []
            seen_matching_images: set[str] = set()
            rejected_matching_images_count = 0
            if isinstance(raw_matching_images, list):
                for raw_img in raw_matching_images:
                    if not isinstance(raw_img, str) or not raw_img.strip():
                        continue
                    img_val = validate_candidate_url(raw_img, verify_live=False)
                    if img_val.is_valid and img_val.normalized_url:
                        dedup_img = img_val.normalized_url.lower()
                        if dedup_img not in seen_matching_images:
                            seen_matching_images.add(dedup_img)
                            valid_matching_images.append(img_val.normalized_url)
                    else:
                        rejected_matching_images_count += 1

            matched_image_url = valid_matching_images[0] if valid_matching_images else None

            raw_rank = page.get("rank")
            site_rank: int | None = None
            if isinstance(raw_rank, int) and not isinstance(raw_rank, bool) and raw_rank >= 1:
                site_rank = raw_rank
            elif isinstance(raw_rank, float) and raw_rank.is_integer() and raw_rank >= 1:
                site_rank = int(raw_rank)

            site_ranked = site_rank is not None and site_rank < COPYSEEKER_UNRANKED_SITE_RANK

            candidates.append(
                ProviderCandidate(
                    source_page_url=page_url,
                    matched_image_url=matched_image_url,
                    page_title=page_title,
                    match_type="copyseeker_page_match",
                    raw_provider_score=None,
                    provider_rank=response_index,
                    evidence={
                        "signal_source": "copyseeker_pages",
                        "matching_images": valid_matching_images,
                        "matching_images_count": len(valid_matching_images),
                        "rejected_matching_images_count": rejected_matching_images_count,
                        "copyseeker_site_rank": site_rank,
                        "copyseeker_site_ranked": site_ranked,
                        "provider_response_index": response_index,
                        "provider_confidence_supplied": False,
                        "provider_rank_meaning": "site_popularity_rank_not_confidence",
                    },
                )
            )

        return ProviderSearchResult(
            provider_name=self.provider_name,
            status=ProviderCallStatus.OK,
            candidates=candidates,
            raw_metadata={
                "pages_returned": len(pages),
                "candidates_parsed": len(candidates),
                "no_match": len(candidates) == 0,
            },
        )
