import io
from pathlib import Path
from unittest.mock import patch

import httpx
from PIL import Image
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.core.config import Settings
from app.core.storage import StorageManager
from app.database.base import Base
from app.models.stage2 import (
    ConfidenceClassification,
    ExtractedImage,
    ImageSearchStatus,
    ImageSourceCandidate,
    ImageSourceSearchJob,
    Stage2Run,
)
from app.models.submission import Submission, SubmissionFile
from app.processing.image_source_discovery import (
    NO_RELIABLE_MATCH_MESSAGE,
    CopyseekerReverseImageProvider,
    DisabledReverseImageProvider,
    GoogleVisionWebDetectionProvider,
    ImageSourceDiscoveryService,
    ProviderCallStatus,
    ProviderCandidate,
    TinEyeReverseImageProvider,
    get_reverse_image_search_provider,
    rank_and_filter_candidates,
    validate_candidate_url,
)
from app.processing.image_source_discovery.copyseeker import COPYSEEKER_MAX_IMAGE_BYTES
from app.schemas.stage2 import ImageSourceCandidateSchema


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


def test_registry_defaults_to_copyseeker_without_fallback_to_other_providers(
    tmp_path: Path,
) -> None:
    img_path = _sample_image_file(tmp_path)

    # Default provider is Copyseeker; even if Google Vision and TinEye keys exist,
    # missing COPYSEEKER_API_KEY must NOT fall back to Google Vision or TinEye.
    settings = Settings(
        copyseeker_api_key=None,
        google_vision_api_key="inactive-google-key",
        tineye_api_key="inactive-tineye-key",
    )
    provider = get_reverse_image_search_provider(settings)
    assert isinstance(provider, CopyseekerReverseImageProvider)
    assert provider.provider_name == "copyseeker"
    configured, status_msg = provider.is_configured()
    assert configured is False
    assert "COPYSEEKER_API_KEY" in status_msg
    assert "inactive-google-key" not in status_msg
    assert "inactive-tineye-key" not in status_msg

    res = provider.search_image(img_path)
    assert res.provider_name == "copyseeker"
    assert res.status == ProviderCallStatus.NOT_CONFIGURED
    assert res.error_code == "missing_api_credentials"
    assert res.candidates == []

    # Legacy adapters remain intact when explicitly selected
    assert isinstance(
        get_reverse_image_search_provider(Settings(reverse_image_search_provider="google_vision")),
        GoogleVisionWebDetectionProvider,
    )
    assert isinstance(
        get_reverse_image_search_provider(Settings(reverse_image_search_provider="tineye")),
        TinEyeReverseImageProvider,
    )
    assert isinstance(
        get_reverse_image_search_provider(Settings(reverse_image_search_provider="none")),
        DisabledReverseImageProvider,
    )


def test_copyseeker_direct_binary_upload_header_and_secret_protection(tmp_path: Path) -> None:
    img_path = _sample_image_file(tmp_path)
    raw_bytes = img_path.read_bytes()
    secret_key = "cs_test_secret_key_never_expose_98765"

    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(
            200,
            json={
                "pages": [
                    {
                        "url": "https://example.com/blog/post-123",
                        "title": "Stunning Night Skyline Photography",
                        "matchingImages": ["https://cdn.example.com/sample.jpg"],
                        "rank": 45000,
                    }
                ]
            },
        )

    settings = Settings(
        copyseeker_api_key=secret_key,
        reverse_image_search_rate_limit_rps=100.0,
        reverse_image_search_max_retries=0,
    )
    # Settings repr must never expose the API key
    assert secret_key not in repr(settings)

    provider = CopyseekerReverseImageProvider(settings, http_client=_mock_client(handler))
    configured, status_msg = provider.is_configured()
    assert configured is True
    assert secret_key not in status_msg

    res = provider.search_image(img_path, mime_type="image/png")
    assert res.success is True
    assert len(captured) == 1

    req = captured[0]
    assert req.method == "POST"
    assert str(req.url) == "https://api.copyseeker.net/reverse-image-search"
    assert "imageUrl" not in str(req.url)
    assert req.headers.get("X-API-Key") == secret_key
    assert req.headers.get("Content-Type") == "image/png"
    assert req.content == raw_bytes

    assert len(res.candidates) == 1
    cand = res.candidates[0]
    assert cand.source_page_url == "https://example.com/blog/post-123"
    assert cand.page_title == "Stunning Night Skyline Photography"
    assert cand.matched_image_url == "https://cdn.example.com/sample.jpg"
    assert cand.raw_provider_score is None
    assert cand.provider_rank == 1
    assert cand.evidence["copyseeker_site_rank"] == 45000
    assert cand.evidence["copyseeker_site_ranked"] is True
    assert cand.evidence["provider_response_index"] == 1
    assert cand.evidence["provider_confidence_supplied"] is False
    assert cand.evidence["provider_rank_meaning"] == "site_popularity_rank_not_confidence"
    assert secret_key not in str(res.raw_metadata)
    assert secret_key not in str(cand.evidence)


def test_copyseeker_zero_one_two_and_many_results_original_order_no_confidence_gating(
    tmp_path: Path,
) -> None:
    img_path = _sample_image_file(tmp_path)

    def _run_copyseeker(payload: dict, *, threshold: float = 0.85):
        provider = CopyseekerReverseImageProvider(
            Settings(
                copyseeker_api_key="cs-test-key",
                reverse_image_search_rate_limit_rps=100.0,
                reverse_image_search_max_retries=0,
            ),
            http_client=_mock_client(lambda _req: httpx.Response(200, json=payload)),
        )
        res = provider.search_image(img_path)
        assert res.success is True
        ranked, rejected = rank_and_filter_candidates(
            provider_name=res.provider_name,
            raw_candidates=res.candidates,
            high_confidence_threshold=threshold,
            max_primary_matches=2,
        )
        return res, ranked, rejected

    # 1. Zero valid results (empty pages list)
    _, ranked_zero, rej_zero = _run_copyseeker({"pages": []})
    assert ranked_zero == []
    assert rej_zero == []

    # 2. Zero valid results when only unsafe/malformed URLs are returned
    _, ranked_unsafe_only, rej_unsafe_only = _run_copyseeker(
        {
            "pages": [
                {
                    "url": "http://127.0.0.1/private-admin.png",
                    "title": "Private Loopback",
                    "matchingImages": ["https://cdn.example.com/ok.jpg"],
                    "rank": 5,
                },
                {
                    "url": "javascript:alert(1)",
                    "title": "XSS URL",
                    "matchingImages": [],
                    "rank": 10,
                },
            ]
        }
    )
    assert ranked_unsafe_only == []
    assert len(rej_unsafe_only) == 2

    # 3. Exactly ONE valid result (even without matchingImages and with 0.99 threshold!)
    _, ranked_one, rej_one = _run_copyseeker(
        {
            "pages": [
                {
                    "url": "https://solo.example.org/artwork/1",
                    "title": "Solo Match Without Matching Image List",
                    "matchingImages": [],
                    "rank": 1000001,
                }
            ]
        },
        threshold=0.99,
    )
    assert rej_one == []
    assert len(ranked_one) == 1
    assert ranked_one[0].is_primary_result is True
    assert ranked_one[0].rank == 1
    assert ranked_one[0].source_page_url == "https://solo.example.org/artwork/1"
    assert ranked_one[0].page_title == "Solo Match Without Matching Image List"
    assert ranked_one[0].raw_provider_score is None
    assert ranked_one[0].similarity_score is None
    assert ranked_one[0].confidence_classification == ConfidenceClassification.PROVIDER_MATCH
    assert ranked_one[0].evidence["confidence_applicable"] is False
    assert ranked_one[0].evidence["confidence_threshold_applied"] is False

    # 4. Exactly TWO valid results -> exact original order preserved (NO re-ranking by site rank!)
    _, ranked_two, rej_two = _run_copyseeker(
        {
            "pages": [
                {
                    "url": "https://first-from-provider.example.org/a",
                    "title": "First From Copyseeker",
                    "matchingImages": ["https://cdn.first.example.org/a.jpg"],
                    "rank": 1000001,
                },
                {
                    "url": "https://second-from-provider.example.com/b",
                    "title": "Second From Copyseeker",
                    "matchingImages": ["https://cdn.second.example.com/b.jpg"],
                    "rank": 15,
                },
            ]
        },
        threshold=0.99,
    )
    assert rej_two == []
    assert [c.source_page_url for c in ranked_two] == [
        "https://first-from-provider.example.org/a",
        "https://second-from-provider.example.com/b",
    ]
    assert [c.is_primary_result for c in ranked_two] == [True, True]
    assert [c.rank for c in ranked_two] == [1, 2]
    assert all(c.raw_provider_score is None and c.similarity_score is None for c in ranked_two)

    # 5. More than two valid results + unsafe URLs mixed in:
    #    - Unsafe URLs rejected
    #    - Original Copyseeker order preserved (never re-ranked by rank, title, or matchingImages)
    #    - Exactly the first two valid results selected as primary (even if threshold=0.95)
    copyseeker_payload = {
        "pages": [
            {
                "url": "http://127.0.0.1/private-admin.png",
                "title": "Private Loopback Should Be Rejected",
                "matchingImages": ["https://cdn.example.com/ok.jpg"],
                "rank": 1,
            },
            {
                "url": "https://unranked-blog.example.org/gallery/piece",
                "title": "First Valid Result (Unranked Site)",
                "matchingImages": ["https://cdn.unranked-blog.example.org/piece.webp"],
                "rank": 1000001,
            },
            {
                "url": "javascript:alert(1)",
                "title": "XSS URL Should Be Rejected",
                "matchingImages": ["https://cdn.example.com/ok2.jpg"],
                "rank": 2,
            },
            {
                "url": "https://example.com/blog/post-123",
                "title": "Second Valid Result (Stunning Night Skyline Photography)",
                "matchingImages": [
                    "https://cdn.example.com/sample.jpg",
                    "https://cdn.example.com/sample-thumb.jpg",
                ],
                "rank": 45000,
            },
            {
                "url": "https://popular-portfolio.example.net/work/skyline",
                "title": "Third Valid Result (Lower Site Rank Must NOT Jump Ahead)",
                "matchingImages": ["https://img.popular-portfolio.example.net/skyline.png"],
                "rank": 10,
            },
            {
                "url": "https://fourth-site.example.com/item",
                "title": "Fourth Valid Result",
                "matchingImages": [],
                "rank": 5,
            },
        ]
    }
    _, ranked_many, rej_many = _run_copyseeker(copyseeker_payload, threshold=0.95)

    assert len(rej_many) == 2
    assert len(ranked_many) == 4
    assert [c.source_page_url for c in ranked_many] == [
        "https://unranked-blog.example.org/gallery/piece",
        "https://example.com/blog/post-123",
        "https://popular-portfolio.example.net/work/skyline",
        "https://fourth-site.example.com/item",
    ]
    assert [c.rank for c in ranked_many] == [1, 2, 3, 4]
    assert [c.is_primary_result for c in ranked_many] == [True, True, False, False]

    primary = [c for c in ranked_many if c.is_primary_result]
    assert len(primary) == 2
    assert primary[0].evidence["copyseeker_site_rank"] == 1000001
    assert primary[1].evidence["copyseeker_site_rank"] == 45000
    assert primary[1].evidence["matching_images"] == [
        "https://cdn.example.com/sample.jpg",
        "https://cdn.example.com/sample-thumb.jpg",
    ]
    assert all(c.raw_provider_score is None for c in ranked_many)
    assert all(c.similarity_score is None for c in ranked_many)
    assert all(c.evidence["confidence_applicable"] is False for c in ranked_many)


def test_copyseeker_empty_no_match_and_service_candidate_normalization(tmp_path: Path) -> None:
    db_path = tmp_path / "copyseeker_service.db"
    engine = create_engine(f"sqlite:///{db_path}", future=True)
    Base.metadata.create_all(bind=engine)
    SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False, expire_on_commit=False)

    storage = StorageManager(tmp_path / "storage")
    storage.ensure_directories()

    img_dir = storage.root / "processed" / "sub_cs" / "extracted"
    img_dir.mkdir(parents=True, exist_ok=True)
    img1_path = img_dir / "img1.png"
    img2_path = img_dir / "img2.png"
    img_bytes = _sample_image_file(tmp_path).read_bytes()
    img1_path.write_bytes(img_bytes)
    img2_path.write_bytes(img_bytes)

    call_idx = 0

    def handler(_req: httpx.Request) -> httpx.Response:
        nonlocal call_idx
        call_idx += 1
        if call_idx == 1:
            return httpx.Response(200, json={"pages": []})
        return httpx.Response(
            200,
            json={
                "pages": [
                    {
                        "url": "https://example.com/blog/post-123",
                        "title": "Stunning Night Skyline Photography",
                        "matchingImages": ["https://cdn.example.com/sample.jpg"],
                        "rank": 45000,
                    },
                    {
                        "url": "https://portfolio.example.org/skyline",
                        "title": "Night Skyline Study",
                        "matchingImages": ["https://cdn.portfolio.example.org/skyline.jpg"],
                        "rank": 8000,
                    },
                    {
                        "url": "https://mirror.example.net/repost",
                        "title": "Skyline Repost",
                        "matchingImages": ["https://mirror.example.net/repost.jpg"],
                        "rank": 1000001,
                    },
                ]
            },
        )

    settings = Settings(
        copyseeker_api_key="cs-live-like-test-key",
        reverse_image_search_rate_limit_rps=100.0,
        reverse_image_search_max_retries=0,
    )
    provider = CopyseekerReverseImageProvider(settings, http_client=_mock_client(handler))
    service = ImageSourceDiscoveryService(storage=storage, settings=settings, provider=provider)

    try:
        with SessionLocal() as db:
            sub = Submission(
                id="sub_cs",
                competition_id="photoshop_battle",
                competition_name="Photoshop Battle",
                original_filename="entry.zip",
                upload_mode="zip",
                status="completed",
                original_storage_path="original/sub_cs",
                processed_storage_path="processed/sub_cs",
            )
            db.add(sub)
            sf = SubmissionFile(
                id="sf_cs",
                submission_id=sub.id,
                original_path="entry.png",
                original_filename="entry.png",
                original_extension=".png",
                file_category="image",
                sha256="0" * 64,
            )
            db.add(sf)
            s2 = Stage2Run(
                id="s2_cs",
                submission_id=sub.id,
                competition_id=sub.competition_id,
                event_code="PSB",
                iit_code="47",
            )
            db.add(s2)
            ext1 = ExtractedImage(
                id="img_no_match",
                submission_id=sub.id,
                stage2_run_id=s2.id,
                parent_file_id=sf.id,
                parent_original_path="entry.png",
                extraction_method="standalone_image",
                is_standalone=True,
                assessable=True,
                mime_type="image/png",
                extracted_storage_path="processed/sub_cs/extracted/img1.png",
            )
            ext2 = ExtractedImage(
                id="img_matched",
                submission_id=sub.id,
                stage2_run_id=s2.id,
                parent_file_id=sf.id,
                parent_original_path="entry2.png",
                extraction_method="standalone_image",
                is_standalone=True,
                assessable=True,
                mime_type="image/png",
                extracted_storage_path="processed/sub_cs/extracted/img2.png",
            )
            db.add_all([ext1, ext2])
            db.flush()

            summary = service.run_for_stage2(db, stage2_run=s2, extracted_images=[ext1, ext2])
            db.commit()

            assert summary["provider"] == "copyseeker"
            assert summary["provider_configured"] is True
            assert summary["images_analysed"] == 2
            assert summary["images_with_high_confidence_match"] == 1
            assert summary["images_no_reliable_match"] == 1
            assert summary["provider_error_count"] == 0

            # Image 1: genuine empty no-match result
            job1 = db.scalars(
                select(ImageSourceSearchJob).where(
                    ImageSourceSearchJob.extracted_image_id == "img_no_match"
                )
            ).one()
            assert job1.search_provider == "copyseeker"
            assert job1.search_status == ImageSearchStatus.NO_RELIABLE_MATCH.value
            assert job1.meets_threshold is False
            assert job1.total_candidates_returned == 0
            assert job1.high_confidence_match_count == 0
            assert job1.summary_message == "No matches found."
            assert job1.raw_evidence_json["confidence_threshold_applied"] is False
            cands1 = list(
                db.scalars(
                    select(ImageSourceCandidate).where(ImageSourceCandidate.search_job_id == job1.id)
                ).all()
            )
            assert cands1 == []

            # Image 2: normalized into ImageSourceCandidate schema with exact Copyseeker
            # original ordering preserved (NOT re-ranked by site rank) and max 2 primary results
            job2 = db.scalars(
                select(ImageSourceSearchJob).where(
                    ImageSourceSearchJob.extracted_image_id == "img_matched"
                )
            ).one()
            assert job2.search_provider == "copyseeker"
            assert job2.search_status == ImageSearchStatus.MATCHES_FOUND.value
            assert job2.top_match_classification == ConfidenceClassification.PROVIDER_MATCH.value
            assert job2.confidence_threshold == 0.0
            assert job2.raw_evidence_json["confidence_threshold_applied"] is False
            assert job2.meets_threshold is True
            assert job2.total_candidates_returned == 3
            assert job2.high_confidence_match_count == 2

            cands2 = list(
                db.scalars(
                    select(ImageSourceCandidate)
                    .where(ImageSourceCandidate.search_job_id == job2.id)
                    .order_by(ImageSourceCandidate.rank.asc())
                ).all()
            )
            assert len(cands2) == 3
            schemas = [ImageSourceCandidateSchema.model_validate(c) for c in cands2]
            assert [s.is_primary_result for s in schemas] == [True, True, False]
            assert [s.source_page_url for s in schemas] == [
                "https://example.com/blog/post-123",
                "https://portfolio.example.org/skyline",
                "https://mirror.example.net/repost",
            ]
            assert schemas[0].page_title == "Stunning Night Skyline Photography"
            assert schemas[0].matched_image_url == "https://cdn.example.com/sample.jpg"
            assert schemas[0].raw_provider_score is None
            assert schemas[0].evidence_json["copyseeker_site_rank"] == 45000
            assert schemas[0].evidence_json["confidence_applicable"] is False
            assert schemas[1].page_title == "Night Skyline Study"
            assert schemas[1].evidence_json["copyseeker_site_rank"] == 8000
            assert schemas[2].evidence_json["copyseeker_site_rank"] == 1000001
    finally:
        engine.dispose()


def test_copyseeker_explicit_error_handling_and_retry_after(tmp_path: Path) -> None:
    img_path = _sample_image_file(tmp_path)
    secret_key = "cs_secret_for_error_tests"

    def _make_provider(handler, *, max_retries: int = 0) -> CopyseekerReverseImageProvider:
        return CopyseekerReverseImageProvider(
            Settings(
                copyseeker_api_key=secret_key,
                reverse_image_search_max_retries=max_retries,
                reverse_image_search_rate_limit_rps=100.0,
            ),
            http_client=_mock_client(handler),
        )

    # 1. Local empty image -> invalid_image without hitting network
    empty_path = tmp_path / "empty.png"
    empty_path.write_bytes(b"")
    called = False

    def fail_if_called(_req: httpx.Request) -> httpx.Response:
        nonlocal called
        called = True
        return httpx.Response(200, json={"pages": []})

    res_empty = _make_provider(fail_if_called).search_image(empty_path)
    assert called is False
    assert res_empty.status == ProviderCallStatus.ERROR
    assert res_empty.error_code == "invalid_image"

    # 2. Local oversized image (> 20 MB) -> invalid_image without hitting network
    oversized_path = tmp_path / "huge.png"
    oversized_path.write_bytes(b"\x00" * (COPYSEEKER_MAX_IMAGE_BYTES + 1))
    res_huge = _make_provider(fail_if_called).search_image(oversized_path)
    assert called is False
    assert res_huge.status == ProviderCallStatus.ERROR
    assert res_huge.error_code == "invalid_image"
    assert res_huge.raw_metadata["reason"] == "image_too_large"

    # 3. HTTP 400 INVALID_IMAGE (not retried)
    attempts_400 = 0

    def handle_400(_req: httpx.Request) -> httpx.Response:
        nonlocal attempts_400
        attempts_400 += 1
        return httpx.Response(
            400, json={"error": "INVALID_IMAGE", "message": "Unsupported image format"}
        )

    res_400 = _make_provider(handle_400, max_retries=2).search_image(img_path)
    assert attempts_400 == 1
    assert res_400.status == ProviderCallStatus.ERROR
    assert res_400.error_code == "invalid_image"
    assert res_400.raw_metadata["provider_error_code"] == "INVALID_IMAGE"

    # 4. HTTP 401 INVALID_API_KEY (not retried, secret redacted even if echoed)
    attempts_401 = 0

    def handle_401(_req: httpx.Request) -> httpx.Response:
        nonlocal attempts_401
        attempts_401 += 1
        return httpx.Response(
            401,
            json={"error": "INVALID_API_KEY", "message": f"Invalid key {secret_key}"},
        )

    res_401 = _make_provider(handle_401, max_retries=2).search_image(img_path)
    assert attempts_401 == 1
    assert res_401.status == ProviderCallStatus.ERROR
    assert res_401.error_code == "invalid_api_key"
    assert secret_key not in (res_401.error_message or "")
    assert secret_key not in str(res_401.raw_metadata)

    # 5. HTTP 403 QUOTA_EXHAUSTED (not retried)
    attempts_quota = 0

    def handle_quota(_req: httpx.Request) -> httpx.Response:
        nonlocal attempts_quota
        attempts_quota += 1
        return httpx.Response(
            403, json={"error": "QUOTA_EXHAUSTED", "message": "Out of credits"}
        )

    res_quota = _make_provider(handle_quota, max_retries=2).search_image(img_path)
    assert attempts_quota == 1
    assert res_quota.status == ProviderCallStatus.ERROR
    assert res_quota.error_code == "quota_exhausted"
    assert res_quota.raw_metadata["provider_error_code"] == "QUOTA_EXHAUSTED"

    # 6. HTTP 403 PLAN_REQUIRED (not retried)
    res_plan = _make_provider(
        lambda _req: httpx.Response(403, json={"error": "PLAN_REQUIRED"}),
        max_retries=2,
    ).search_image(img_path)
    assert res_plan.status == ProviderCallStatus.ERROR
    assert res_plan.error_code == "plan_required"
    assert res_plan.raw_metadata["provider_error_code"] == "PLAN_REQUIRED"

    # 7. HTTP 429 RATE_LIMITED with Retry-After header (no retries)
    res_429 = _make_provider(
        lambda _req: httpx.Response(
            429,
            headers={"Retry-After": "12"},
            json={"error": "RATE_LIMITED"},
        ),
        max_retries=0,
    ).search_image(img_path)
    assert res_429.status == ProviderCallStatus.RATE_LIMITED
    assert res_429.error_code == "rate_limited"
    assert res_429.raw_metadata["retry_after_seconds"] == 12.0
    assert "12s" in (res_429.error_message or "")

    # 8. HTTP 429 RATE_LIMITED respects Retry-After sleep and succeeds on retry
    rl_attempts = 0

    def handle_429_then_ok(_req: httpx.Request) -> httpx.Response:
        nonlocal rl_attempts
        rl_attempts += 1
        if rl_attempts == 1:
            return httpx.Response(
                429, headers={"Retry-After": "3"}, json={"error": "RATE_LIMITED"}
            )
        return httpx.Response(200, json={"pages": []})

    with patch("app.processing.image_source_discovery.copyseeker.time.sleep") as mock_sleep:
        res_retry_ok = _make_provider(handle_429_then_ok, max_retries=1).search_image(img_path)
    assert rl_attempts == 2
    mock_sleep.assert_any_call(3.0)
    assert res_retry_ok.status == ProviderCallStatus.OK
    assert res_retry_ok.candidates == []

    # 9. Timeout
    def raise_timeout(_req: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out")

    res_to = _make_provider(raise_timeout, max_retries=0).search_image(img_path)
    assert res_to.status == ProviderCallStatus.TIMEOUT
    assert res_to.error_code == "provider_timeout"

    # 10. Server unavailable (HTTP 503)
    res_503 = _make_provider(
        lambda _req: httpx.Response(503, text="Service Unavailable"),
        max_retries=0,
    ).search_image(img_path)
    assert res_503.status == ProviderCallStatus.UNAVAILABLE

    # 11. Malformed responses (bad JSON + missing pages list)
    res_bad_json = _make_provider(
        lambda _req: httpx.Response(200, text="NOT_JSON{{{")
    ).search_image(img_path)
    assert res_bad_json.status == ProviderCallStatus.MALFORMED_RESPONSE

    res_bad_schema = _make_provider(
        lambda _req: httpx.Response(200, json={"unexpected": []})
    ).search_image(img_path)
    assert res_bad_schema.status == ProviderCallStatus.MALFORMED_RESPONSE

    res_pages_not_list = _make_provider(
        lambda _req: httpx.Response(200, json={"pages": "not-a-list"})
    ).search_image(img_path)
    assert res_pages_not_list.status == ProviderCallStatus.MALFORMED_RESPONSE


def test_naming_config_endpoint_confidence_applicability_by_provider() -> None:
    from fastapi.testclient import TestClient

    from app.main import app

    client = TestClient(app)

    # Copyseeker: confidence scoring is NOT applicable and 0.85 threshold must not be presented
    cs_secret = "cs_live_secret_never_expose_config"
    cs_settings = Settings(
        reverse_image_search_provider="copyseeker",
        copyseeker_api_key=cs_secret,
        reverse_image_search_high_confidence_threshold=0.85,
        reverse_image_search_max_primary_matches=2,
    )
    with patch("app.api.routes.stage2.get_settings", return_value=cs_settings):
        resp = client.get("/api/v1/naming/config")
    assert resp.status_code == 200
    assert cs_secret not in resp.text
    ris = resp.json()["reverse_image_search"]
    assert ris["provider"] == "copyseeker"
    assert ris["configured"] is True
    assert ris["confidence_scoring_applicable"] is False
    assert ris["high_confidence_threshold"] is None
    assert "not applicable" in ris["confidence_scoring_note"].lower()
    assert ris["max_primary_matches"] == 2

    # Google Vision: preserves confidence threshold behaviour
    gv_secret = "gv_secret_never_expose_config"
    gv_settings = Settings(
        reverse_image_search_provider="google_vision",
        google_vision_api_key=gv_secret,
        reverse_image_search_high_confidence_threshold=0.85,
        reverse_image_search_max_primary_matches=2,
    )
    with patch("app.api.routes.stage2.get_settings", return_value=gv_settings):
        resp = client.get("/api/v1/naming/config")
    assert resp.status_code == 200
    assert gv_secret not in resp.text
    ris = resp.json()["reverse_image_search"]
    assert ris["provider"] == "google_vision"
    assert ris["configured"] is True
    assert ris["confidence_scoring_applicable"] is True
    assert ris["high_confidence_threshold"] == 0.85
    assert "confidence_scoring_note" not in ris
    assert ris["max_primary_matches"] == 2

    # TinEye: preserves confidence threshold behaviour
    te_secret = "tineye_secret_never_expose_config"
    te_settings = Settings(
        reverse_image_search_provider="tineye",
        tineye_api_key=te_secret,
        reverse_image_search_high_confidence_threshold=0.85,
        reverse_image_search_max_primary_matches=2,
    )
    with patch("app.api.routes.stage2.get_settings", return_value=te_settings):
        resp = client.get("/api/v1/naming/config")
    assert resp.status_code == 200
    assert te_secret not in resp.text
    ris = resp.json()["reverse_image_search"]
    assert ris["provider"] == "tineye"
    assert ris["configured"] is True
    assert ris["confidence_scoring_applicable"] is True
    assert ris["high_confidence_threshold"] == 0.85
    assert "confidence_scoring_note" not in ris
    assert ris["max_primary_matches"] == 2
