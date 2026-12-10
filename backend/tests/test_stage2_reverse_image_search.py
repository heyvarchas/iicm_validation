import io
from pathlib import Path

import httpx
from PIL import Image

from app.core.config import Settings
from app.models.stage2 import ConfidenceClassification
from app.processing.image_source_discovery import (
    GoogleVisionWebDetectionProvider,
    ProviderCallStatus,
    ProviderCandidate,
    TinEyeReverseImageProvider,
    rank_and_filter_candidates,
    validate_candidate_url,
)


def _sample_image_file(tmp_path: Path) -> Path:
    path = tmp_path / "sample.png"
    buf = io.BytesIO()
    Image.new("RGB", (64, 64), (100, 150, 200)).save(buf, format="PNG")
    path.write_bytes(buf.getvalue())
    return path


def _mock_client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_google_vision_two_high_confidence_matches_and_top2_cap(tmp_path: Path) -> None:
    img_path = _sample_image_file(tmp_path)

    vision_payload = {
        "responses": [
            {
                "webDetection": {
                    "fullMatchingImages": [
                        {"url": "https://cdn.artstation.com/artwork/123.jpg"},
                        {"url": "https://images.unsplash.com/photo-999.jpg"},
                        {"url": "https://cdn.behance.net/project/777.jpg"},
                    ],
                    "pagesWithMatchingImages": [
                        {
                            "url": "https://www.artstation.com/artwork/abc123",
                            "pageTitle": "Cyberpunk Skyline Study",
                            "fullMatchingImages": [
                                {"url": "https://cdn.artstation.com/artwork/123.jpg"}
                            ],
                        },
                        {
                            "url": "https://unsplash.com/photos/skyline-999",
                            "pageTitle": "Neon Skyline Photo",
                            "fullMatchingImages": [
                                {"url": "https://images.unsplash.com/photo-999.jpg"}
                            ],
                        },
                        {
                            "url": "https://www.behance.net/gallery/777/skyline",
                            "pageTitle": "Third High-Confidence Source",
                            "fullMatchingImages": [
                                {"url": "https://cdn.behance.net/project/777.jpg"}
                            ],
                        },
                    ],
                    "visuallySimilarImages": [
                        {"url": "https://example.org/similar-only.jpg"}
                    ],
                }
            }
        ]
    }

    client = _mock_client(lambda _req: httpx.Response(200, json=vision_payload))
    provider = GoogleVisionWebDetectionProvider(
        Settings(google_vision_api_key="test-key", reverse_image_search_rate_limit_rps=100.0),
        http_client=client,
    )
    res = provider.search_image(img_path)
    assert res.success is True
    assert res.status == ProviderCallStatus.OK

    ranked, rejected = rank_and_filter_candidates(
        provider_name=res.provider_name,
        raw_candidates=res.candidates,
        high_confidence_threshold=0.85,
        max_primary_matches=2,
    )
    assert rejected == []
    primary = [c for c in ranked if c.is_primary_result]
    assert len(primary) == 2  # Maximum 2 shown in primary report!
    assert all(c.meets_threshold for c in primary)
    assert all(c.confidence_classification == ConfidenceClassification.HIGH_CONFIDENCE for c in primary)
    # All 4 valid candidates retained internally for audit
    assert len(ranked) == 4
    # Visually similar candidate is NEVER high-confidence
    similar = [c for c in ranked if c.match_type == "visually_similar_image"]
    assert len(similar) == 1
    assert similar[0].meets_threshold is False
    assert similar[0].is_primary_result is False


def test_one_high_confidence_match_and_low_confidence_filtering(tmp_path: Path) -> None:
    img_path = _sample_image_file(tmp_path)
    vision_payload = {
        "responses": [
            {
                "webDetection": {
                    "pagesWithMatchingImages": [
                        {
                            "url": "https://commons.wikimedia.org/wiki/File:Poster.jpg",
                            "pageTitle": "Wikimedia Original",
                            "fullMatchingImages": [
                                {"url": "https://upload.wikimedia.org/poster.jpg"}
                            ],
                        },
                        {
                            "url": "https://blog.example.com/partial-crop",
                            "pageTitle": "Partial Crop",
                            "partialMatchingImages": [
                                {"url": "https://blog.example.com/crop.jpg"}
                            ],
                        },
                    ],
                }
            }
        ]
    }
    client = _mock_client(lambda _req: httpx.Response(200, json=vision_payload))
    provider = GoogleVisionWebDetectionProvider(
        Settings(google_vision_api_key="test-key", reverse_image_search_rate_limit_rps=100.0),
        http_client=client,
    )
    res = provider.search_image(img_path)
    ranked, _ = rank_and_filter_candidates(
        provider_name=res.provider_name,
        raw_candidates=res.candidates,
        high_confidence_threshold=0.85,
        max_primary_matches=2,
    )
    primary = [c for c in ranked if c.is_primary_result]
    assert len(primary) == 1
    assert primary[0].source_page_url == "https://commons.wikimedia.org/wiki/File:Poster.jpg"


def test_no_reliable_match_and_low_confidence_only_candidates() -> None:
    raw = [
        ProviderCandidate(
            source_page_url="https://example.com/vaguely-similar-1",
            match_type="visually_similar_image",
            provider_rank=1,
        ),
        ProviderCandidate(
            source_page_url="https://example.com/partial-crop-2",
            match_type="partial_matching_image",
            provider_rank=2,
        ),
    ]
    ranked, _ = rank_and_filter_candidates(
        provider_name="google_vision",
        raw_candidates=raw,
        high_confidence_threshold=0.85,
    )
    assert len(ranked) == 2
    assert [c for c in ranked if c.is_primary_result] == []
    assert all(not c.meets_threshold for c in ranked)


def test_invalid_urls_are_strictly_rejected() -> None:
    invalid_urls = [
        "",
        "javascript:alert(1)",
        "data:image/png;base64,AAAA",
        "ftp://files.example.com/img.png",
        "http://localhost:8000/secret",
        "http://127.0.0.1/internal.png",
        "http://192.168.1.10/private.png",
        "https://not a valid url/img.png",
        "https://singlelabelhost/page",
    ]
    for u in invalid_urls:
        assert validate_candidate_url(u).is_valid is False, f"Expected invalid: {u}"

    assert validate_candidate_url("https://www.artstation.com/artwork/123").is_valid is True

    ranked, rejected = rank_and_filter_candidates(
        provider_name="google_vision",
        raw_candidates=[
            ProviderCandidate(source_page_url="javascript:alert(1)", match_type="full_matching_image"),
            ProviderCandidate(source_page_url="http://127.0.0.1/img.jpg", match_type="full_matching_image"),
            ProviderCandidate(source_page_url="https://valid.example.com/post", match_type="full_matching_image"),
        ],
    )
    assert len(rejected) == 2
    assert len(ranked) == 1
    assert ranked[0].source_page_url == "https://valid.example.com/post"


def test_provider_errors_timeout_rate_limit_unavailable_missing_creds_and_malformed(
    tmp_path: Path,
) -> None:
    img_path = _sample_image_file(tmp_path)

    # 1. Missing API credentials -> never fabricates results
    unconfigured = GoogleVisionWebDetectionProvider(
        Settings(google_vision_api_key=None, reverse_image_search_max_retries=0)
    )
    assert unconfigured.is_configured()[0] is False
    res_nc = unconfigured.search_image(img_path)
    assert res_nc.status == ProviderCallStatus.NOT_CONFIGURED
    assert res_nc.candidates == []

    # 2. Timeout
    def raise_timeout(_req):
        raise httpx.ReadTimeout("timed out")

    p_to = GoogleVisionWebDetectionProvider(
        Settings(
            google_vision_api_key="k",
            reverse_image_search_max_retries=0,
            reverse_image_search_rate_limit_rps=100.0,
        ),
        http_client=_mock_client(raise_timeout),
    )
    assert p_to.search_image(img_path).status == ProviderCallStatus.TIMEOUT

    # 3. Rate limit (HTTP 429)
    p_rl = GoogleVisionWebDetectionProvider(
        Settings(
            google_vision_api_key="k",
            reverse_image_search_max_retries=0,
            reverse_image_search_rate_limit_rps=100.0,
        ),
        http_client=_mock_client(lambda _req: httpx.Response(429, text="Too Many Requests")),
    )
    assert p_rl.search_image(img_path).status == ProviderCallStatus.RATE_LIMITED

    # 4. Provider unavailable (HTTP 503)
    p_unavail = GoogleVisionWebDetectionProvider(
        Settings(
            google_vision_api_key="k",
            reverse_image_search_max_retries=0,
            reverse_image_search_rate_limit_rps=100.0,
        ),
        http_client=_mock_client(lambda _req: httpx.Response(503, text="Service Unavailable")),
    )
    assert p_unavail.search_image(img_path).status == ProviderCallStatus.UNAVAILABLE

    # 5. Malformed response (invalid JSON + wrong schema)
    p_bad_json = GoogleVisionWebDetectionProvider(
        Settings(
            google_vision_api_key="k",
            reverse_image_search_max_retries=0,
            reverse_image_search_rate_limit_rps=100.0,
        ),
        http_client=_mock_client(lambda _req: httpx.Response(200, text="NOT_JSON{{{")),
    )
    assert p_bad_json.search_image(img_path).status == ProviderCallStatus.MALFORMED_RESPONSE

    p_bad_schema = GoogleVisionWebDetectionProvider(
        Settings(
            google_vision_api_key="k",
            reverse_image_search_max_retries=0,
            reverse_image_search_rate_limit_rps=100.0,
        ),
        http_client=_mock_client(lambda _req: httpx.Response(200, json={"unexpected": True})),
    )
    assert p_bad_schema.search_image(img_path).status == ProviderCallStatus.MALFORMED_RESPONSE


def test_tineye_provider_adapter_with_mocked_response(tmp_path: Path) -> None:
    img_path = _sample_image_file(tmp_path)
    tineye_body = {
        "stats": {"total_results": 2},
        "results": {
            "matches": [
                {
                    "score": 94.5,
                    "width": 1920,
                    "height": 1080,
                    "domain": "pexels.com",
                    "image_url": "https://images.pexels.com/photos/1/pic.jpeg",
                    "backlinks": [
                        {
                            "backlink": "https://www.pexels.com/photo/sample-1/",
                            "url": "https://images.pexels.com/photos/1/pic.jpeg",
                            "crawl_date": "2026-01-15",
                        }
                    ],
                },
                {
                    "score": 61.0,
                    "width": 800,
                    "height": 600,
                    "domain": "smallblog.org",
                    "backlinks": [
                        {
                            "backlink": "https://smallblog.org/low-match",
                            "url": "https://smallblog.org/img.jpg",
                        }
                    ],
                },
            ]
        },
    }
    provider = TinEyeReverseImageProvider(
        Settings(
            reverse_image_search_provider="tineye",
            tineye_api_key="tineye-test-key",
            reverse_image_search_max_retries=0,
            reverse_image_search_rate_limit_rps=100.0,
        ),
        http_client=_mock_client(lambda _req: httpx.Response(200, json=tineye_body)),
    )
    res = provider.search_image(img_path)
    assert res.success is True
    ranked, _ = rank_and_filter_candidates(
        provider_name="tineye",
        raw_candidates=res.candidates,
        high_confidence_threshold=0.85,
    )
    primary = [c for c in ranked if c.is_primary_result]
    assert len(primary) == 1
    assert primary[0].source_page_url == "https://www.pexels.com/photo/sample-1/"
    assert primary[0].similarity_score >= 0.94
