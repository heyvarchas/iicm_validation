from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.storage import StorageManager
from app.models.stage2 import (
    ConfidenceClassification,
    ExtractedImage,
    ImageSearchStatus,
    ImageSourceCandidate,
    ImageSourceSearchJob,
    Stage2Run,
)
from app.processing.image_source_discovery.base import (
    ProviderCallStatus,
    ReverseImageSearchProvider,
)
from app.processing.image_source_discovery.ranking import rank_and_filter_candidates
from app.processing.image_source_discovery.registry import get_reverse_image_search_provider

NO_RELIABLE_MATCH_MESSAGE = "No reliable online match found."


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _map_provider_error_status(call_status: ProviderCallStatus) -> ImageSearchStatus:
    return {
        ProviderCallStatus.NOT_CONFIGURED: ImageSearchStatus.PROVIDER_NOT_CONFIGURED,
        ProviderCallStatus.TIMEOUT: ImageSearchStatus.PROVIDER_TIMEOUT,
        ProviderCallStatus.RATE_LIMITED: ImageSearchStatus.PROVIDER_RATE_LIMITED,
        ProviderCallStatus.UNAVAILABLE: ImageSearchStatus.PROVIDER_UNAVAILABLE,
        ProviderCallStatus.MALFORMED_RESPONSE: ImageSearchStatus.PROVIDER_ERROR,
        ProviderCallStatus.ERROR: ImageSearchStatus.PROVIDER_ERROR,
    }.get(call_status, ImageSearchStatus.PROVIDER_ERROR)


class ImageSourceDiscoveryService:
    """
    Executes reverse-image source discovery for extracted images in a Stage 2 run,
    reusing results across exact SHA-256 duplicates, validating URLs, ranking candidates,
    and persisting full audit records.
    """

    def __init__(
        self,
        *,
        storage: StorageManager,
        settings: Settings | None = None,
        provider: ReverseImageSearchProvider | None = None,
    ) -> None:
        self.storage = storage
        self.settings = settings or get_settings()
        self.provider = provider or get_reverse_image_search_provider(self.settings)

    def run_for_stage2(
        self,
        db: Session,
        *,
        stage2_run: Stage2Run,
        extracted_images: list[ExtractedImage],
    ) -> dict[str, Any]:
        configured, provider_msg = self.provider.is_configured()
        stage2_run.search_provider = self.provider.provider_name
        stage2_run.provider_configured = configured
        stage2_run.provider_status_message = provider_msg

        threshold = self.settings.reverse_image_search_high_confidence_threshold
        max_primary = self.settings.reverse_image_search_max_primary_matches
        verify_live = self.settings.reverse_image_search_validate_live_urls

        # Map original ExtractedImage.id -> persisted ImageSourceSearchJob for exact-dup reuse
        completed_jobs_by_image_id: dict[str, ImageSourceSearchJob] = {}
        completed_candidates_by_job_id: dict[str, list[ImageSourceCandidate]] = {}

        analysed_count = 0
        high_conf_count = 0
        no_match_count = 0
        provider_error_count = 0

        for image in extracted_images:
            # 1. Non-assessable asset
            if not image.assessable:
                job = ImageSourceSearchJob(
                    submission_id=stage2_run.submission_id,
                    stage2_run_id=stage2_run.id,
                    extracted_image_id=image.id,
                    parent_file_id=image.parent_file_id,
                    search_provider=self.provider.provider_name,
                    search_status=ImageSearchStatus.NOT_ASSESSABLE.value,
                    confidence_threshold=threshold,
                    top_match_classification=ConfidenceClassification.NOT_ASSESSABLE.value,
                    meets_threshold=False,
                    summary_message=image.not_assessable_reason or "Image is not assessable.",
                    searched_at=_utc_now(),
                )
                db.add(job)
                db.flush()
                continue

            # 2. Filtered out as insignificant icon/UI chrome
            if image.filtered_out:
                job = ImageSourceSearchJob(
                    submission_id=stage2_run.submission_id,
                    stage2_run_id=stage2_run.id,
                    extracted_image_id=image.id,
                    parent_file_id=image.parent_file_id,
                    search_provider=self.provider.provider_name,
                    search_status=ImageSearchStatus.FILTERED_OUT.value,
                    confidence_threshold=threshold,
                    top_match_classification=ConfidenceClassification.FILTERED_OUT.value,
                    meets_threshold=False,
                    summary_message=image.filter_reason or "Filtered out by size/UI criteria.",
                    searched_at=_utc_now(),
                )
                db.add(job)
                db.flush()
                continue

            # 3. Exact SHA-256 duplicate -> reuse primary image's search result cleanly
            if image.is_exact_duplicate and image.duplicate_of_image_id in completed_jobs_by_image_id:
                orig_job = completed_jobs_by_image_id[image.duplicate_of_image_id]
                reused_job = ImageSourceSearchJob(
                    submission_id=stage2_run.submission_id,
                    stage2_run_id=stage2_run.id,
                    extracted_image_id=image.id,
                    parent_file_id=image.parent_file_id,
                    search_provider=orig_job.search_provider,
                    search_status=orig_job.search_status,
                    confidence_threshold=orig_job.confidence_threshold,
                    total_candidates_returned=orig_job.total_candidates_returned,
                    high_confidence_match_count=orig_job.high_confidence_match_count,
                    top_match_classification=orig_job.top_match_classification,
                    meets_threshold=orig_job.meets_threshold,
                    summary_message=orig_job.summary_message,
                    error_code=orig_job.error_code,
                    error_details=orig_job.error_details,
                    reused_from_job_id=orig_job.id,
                    raw_evidence_json={
                        "reused_from_image_id": image.duplicate_of_image_id,
                        "reused_from_job_id": orig_job.id,
                    },
                    searched_at=_utc_now(),
                )
                db.add(reused_job)
                db.flush()

                for src_cand in completed_candidates_by_job_id.get(orig_job.id, []):
                    db.add(
                        ImageSourceCandidate(
                            search_job_id=reused_job.id,
                            extracted_image_id=image.id,
                            rank=src_cand.rank,
                            is_primary_result=src_cand.is_primary_result,
                            source_page_url=src_cand.source_page_url,
                            matched_image_url=src_cand.matched_image_url,
                            page_title=src_cand.page_title,
                            domain=src_cand.domain,
                            match_type=src_cand.match_type,
                            raw_provider_score=src_cand.raw_provider_score,
                            similarity_score=src_cand.similarity_score,
                            score_explanation=src_cand.score_explanation,
                            confidence_classification=src_cand.confidence_classification,
                            meets_threshold=src_cand.meets_threshold,
                            url_validated=src_cand.url_validated,
                            url_validation_note=src_cand.url_validation_note,
                            evidence_json=dict(src_cand.evidence_json or {}),
                        )
                    )

                if orig_job.search_status in (
                    ImageSearchStatus.MATCHES_FOUND.value,
                    ImageSearchStatus.NO_RELIABLE_MATCH.value,
                ):
                    analysed_count += 1
                    if orig_job.meets_threshold:
                        high_conf_count += 1
                    else:
                        no_match_count += 1
                elif orig_job.search_status.startswith("provider_"):
                    provider_error_count += 1
                db.flush()
                continue

            # 4. Missing storage artifact guard
            if not image.extracted_storage_path:
                job = ImageSourceSearchJob(
                    submission_id=stage2_run.submission_id,
                    stage2_run_id=stage2_run.id,
                    extracted_image_id=image.id,
                    parent_file_id=image.parent_file_id,
                    search_provider=self.provider.provider_name,
                    search_status=ImageSearchStatus.NOT_ASSESSABLE.value,
                    confidence_threshold=threshold,
                    top_match_classification=ConfidenceClassification.NOT_ASSESSABLE.value,
                    meets_threshold=False,
                    summary_message="Extracted image artifact missing on disk.",
                    searched_at=_utc_now(),
                )
                db.add(job)
                db.flush()
                continue

            # 5. Call configured reverse-image search provider
            image_disk_path = (self.storage.root / image.extracted_storage_path).resolve()
            provider_res = self.provider.search_image(
                image_disk_path,
                mime_type=image.mime_type,
            )

            if not provider_res.success:
                err_status = _map_provider_error_status(provider_res.status)
                provider_error_count += 1
                job = ImageSourceSearchJob(
                    submission_id=stage2_run.submission_id,
                    stage2_run_id=stage2_run.id,
                    extracted_image_id=image.id,
                    parent_file_id=image.parent_file_id,
                    search_provider=provider_res.provider_name,
                    search_status=err_status.value,
                    confidence_threshold=threshold,
                    top_match_classification=ConfidenceClassification.PROVIDER_ERROR.value,
                    meets_threshold=False,
                    summary_message=provider_res.error_message
                    or "Reverse image search provider error.",
                    error_code=provider_res.error_code,
                    error_details=provider_res.error_message,
                    raw_evidence_json=provider_res.raw_metadata,
                    searched_at=_utc_now(),
                )
                db.add(job)
                db.flush()
                completed_jobs_by_image_id[image.id] = job
                completed_candidates_by_job_id[job.id] = []
                continue

            # 6. Validate URLs, rank/order, and select primary matches
            is_copyseeker = provider_res.provider_name == "copyseeker"
            ranked, rejected_url_notes = rank_and_filter_candidates(
                provider_name=provider_res.provider_name,
                raw_candidates=provider_res.candidates,
                high_confidence_threshold=threshold,
                max_primary_matches=max_primary,
                verify_live_urls=verify_live,
            )
            primary_matches = [c for c in ranked if c.is_primary_result]
            analysed_count += 1

            if primary_matches:
                high_conf_count += 1
                search_status = ImageSearchStatus.MATCHES_FOUND
                if is_copyseeker:
                    top_class = ConfidenceClassification.PROVIDER_MATCH
                    summary_msg = (
                        f"Found {len(primary_matches)} online source "
                        f"{'match' if len(primary_matches) == 1 else 'matches'} "
                        "(Copyseeker; original provider order, no confidence score supplied)."
                    )
                else:
                    top_class = ConfidenceClassification.HIGH_CONFIDENCE
                    summary_msg = (
                        f"Found {len(primary_matches)} high-confidence online source "
                        f"{'match' if len(primary_matches) == 1 else 'matches'}."
                    )
                meets = True
            else:
                no_match_count += 1
                search_status = ImageSearchStatus.NO_RELIABLE_MATCH
                top_class = ConfidenceClassification.NO_RELIABLE_MATCH
                meets = False
                summary_msg = (
                    "No matches found." if is_copyseeker else NO_RELIABLE_MATCH_MESSAGE
                )

            job = ImageSourceSearchJob(
                submission_id=stage2_run.submission_id,
                stage2_run_id=stage2_run.id,
                extracted_image_id=image.id,
                parent_file_id=image.parent_file_id,
                search_provider=provider_res.provider_name,
                search_status=search_status.value,
                confidence_threshold=0.0 if is_copyseeker else threshold,
                total_candidates_returned=len(ranked),
                high_confidence_match_count=len(primary_matches),
                top_match_classification=top_class.value,
                meets_threshold=meets,
                summary_message=summary_msg,
                raw_evidence_json={
                    "provider_metadata": provider_res.raw_metadata,
                    "rejected_invalid_urls": rejected_url_notes,
                    "confidence_threshold_applied": not is_copyseeker,
                },
                searched_at=_utc_now(),
            )
            db.add(job)
            db.flush()

            persisted_cands: list[ImageSourceCandidate] = []
            for rc in ranked:
                cand_row = ImageSourceCandidate(
                    search_job_id=job.id,
                    extracted_image_id=image.id,
                    rank=rc.rank,
                    is_primary_result=rc.is_primary_result,
                    source_page_url=rc.source_page_url,
                    matched_image_url=rc.matched_image_url,
                    page_title=rc.page_title,
                    domain=rc.domain,
                    match_type=rc.match_type,
                    raw_provider_score=rc.raw_provider_score,
                    similarity_score=(
                        rc.similarity_score if rc.similarity_score is not None else 0.0
                    ),
                    score_explanation=rc.score_explanation,
                    confidence_classification=rc.confidence_classification.value,
                    meets_threshold=rc.meets_threshold,
                    url_validated=rc.url_validated,
                    url_validation_note=rc.url_validation_note,
                    evidence_json=rc.evidence,
                )
                db.add(cand_row)
                persisted_cands.append(cand_row)

            db.flush()
            completed_jobs_by_image_id[image.id] = job
            completed_candidates_by_job_id[job.id] = persisted_cands

        stage2_run.images_analysed = analysed_count
        stage2_run.images_with_high_confidence_match = high_conf_count
        stage2_run.images_no_reliable_match = no_match_count
        stage2_run.provider_error_count = provider_error_count
        db.flush()

        return {
            "provider": self.provider.provider_name,
            "provider_configured": configured,
            "provider_status_message": provider_msg,
            "images_analysed": analysed_count,
            "images_with_high_confidence_match": high_conf_count,
            "images_no_reliable_match": no_match_count,
            "provider_error_count": provider_error_count,
        }
