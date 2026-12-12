"""Unified evidence retrieval service for a marketing request."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from data.csv_loader import MarketingRequest
from data.db import DatabaseManager
from data.repositories import (
    ABTestRepository,
    AdLimitRepository,
    AdvertisementRepository,
    CampaignRepository,
    DeliveryRepository,
    OutcomeRepository,
    ScopeRepository,
    SecondaryMetricsRepository,
    VideoSegmentRepository,
)
from data.validator import ValidationReport, validate_case_evidence


@dataclass
class CaseEvidence:
    """Complete, cutoff-filtered evidence bundle for a single marketing request."""

    request: dict[str, Any]
    campaign_brief: dict[str, Any]
    eligible_scopes: list[dict[str, Any]]
    ineligible_scopes: list[dict[str, Any]]
    campaign_ads: list[dict[str, Any]]
    peer_ads: list[dict[str, Any]]
    deliveries: list[dict[str, Any]]
    latest_outcomes: dict[str, dict[str, Any]]
    all_outcomes: list[dict[str, Any]]
    latest_secondary: dict[str, dict[str, Any]]
    all_secondary: list[dict[str, Any]]
    active_ad_limits: dict[tuple[str, str], dict[str, Any]]
    ab_tests: list[dict[str, Any]]
    video_segments: list[dict[str, Any]]
    media_paths: list[str]
    validation: ValidationReport


class EvidenceRetriever:
    """Orchestrates all repositories to retrieve cutoff-safe evidence for a request."""

    def __init__(self, dataset_dir: str | Path):
        self.dataset_dir = Path(dataset_dir)
        self.db = DatabaseManager(self.dataset_dir, read_only=True)
        self.campaigns = CampaignRepository(self.dataset_dir)
        self.ads = AdvertisementRepository(self.db, self.dataset_dir)
        self.scopes = ScopeRepository(self.db)
        self.deliveries = DeliveryRepository(self.db)
        self.outcomes = OutcomeRepository(self.db)
        self.secondary = SecondaryMetricsRepository(self.db)
        self.ad_limits = AdLimitRepository(self.db)
        self.ab_tests = ABTestRepository(self.db)
        self.video_segments = VideoSegmentRepository(self.db)

    def retrieve(self, request: MarketingRequest | dict[str, Any]) -> CaseEvidence:
        """Retrieve all relevant, cutoff-filtered evidence for a marketing request."""
        req = request.to_dict() if isinstance(request, MarketingRequest) else dict(request)
        cid = str(req["case_id"])
        camp_id = str(req["campaign_id"])
        as_of = str(req["as_of"])
        event = str(req["success_event"])
        sec_metric = str(req["secondary_metric"])

        brief = self.campaigns.get_brief(camp_id)
        all_scopes = self.scopes.get_by_case(cid)
        elig_scopes = [s for s in all_scopes if s.get("eligible") == 1]
        inelig_scopes = [s for s in all_scopes if s.get("eligible") != 1]
        scope_ids = [str(s["scope_id"]) for s in all_scopes]

        all_ads = self.ads.get_by_campaign(camp_id)
        camp_ads = [a for a in all_ads if a.get("ad_source") == "campaign"]
        peer_ads = [a for a in all_ads if a.get("ad_source") == "peer"]
        media_paths = [str(a["media_path"]) for a in all_ads if a.get("media_path")]

        deliveries = self.deliveries.get_by_scopes(scope_ids, as_of)
        deliv_ids = [str(d["delivery_id"]) for d in deliveries]

        latest_outcomes = self.outcomes.get_latest_by_delivery(deliv_ids, event, as_of)
        all_outcomes = self.outcomes.get_reports(deliv_ids, as_of)
        latest_secondary = self.secondary.get_latest_by_delivery(deliv_ids, sec_metric, as_of)
        all_secondary = self.secondary.get_reports(deliv_ids, as_of)
        active_limits = self.ad_limits.get_active_by_scopes(scope_ids, as_of)
        ab_tests = self.ab_tests.get_by_deliveries(deliv_ids, as_of)
        video_segments = self.video_segments.get_by_deliveries(deliv_ids, as_of)

        validation = validate_case_evidence(
            request=req,
            scopes=all_scopes,
            ads=all_ads,
            deliveries=deliveries,
            outcomes_by_delivery=latest_outcomes,
            secondary_by_delivery=latest_secondary,
            ad_limits=active_limits,
        )

        return CaseEvidence(
            request=req,
            campaign_brief=brief,
            eligible_scopes=elig_scopes,
            ineligible_scopes=inelig_scopes,
            campaign_ads=camp_ads,
            peer_ads=peer_ads,
            deliveries=deliveries,
            latest_outcomes=latest_outcomes,
            all_outcomes=all_outcomes,
            latest_secondary=latest_secondary,
            all_secondary=all_secondary,
            active_ad_limits=active_limits,
            ab_tests=ab_tests,
            video_segments=video_segments,
            media_paths=media_paths,
            validation=validation,
        )

    def close(self) -> None:
        self.db.close_all()

    def __enter__(self) -> "EvidenceRetriever":
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.close()


def retrieve_case_evidence(
    request: MarketingRequest | dict[str, Any], dataset_dir: str | Path
) -> CaseEvidence:
    """Convenience function to retrieve CaseEvidence for a single marketing request."""
    with EvidenceRetriever(dataset_dir) as retriever:
        return retriever.retrieve(request)
