"""Data engineering and evidence retrieval package."""

from data.csv_loader import (
    CSVValidationError,
    MarketingRequest,
    load_marketing_requests,
    load_marketing_requests_df,
)
from data.db import DatabaseConnectionError, DatabaseManager, SQLITE_DATABASES
from data.evidence import CaseEvidence, EvidenceRetriever, retrieve_case_evidence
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

__all__ = [
    "ABTestRepository",
    "AdLimitRepository",
    "AdvertisementRepository",
    "CampaignRepository",
    "CaseEvidence",
    "CSVValidationError",
    "DatabaseConnectionError",
    "DatabaseManager",
    "DeliveryRepository",
    "EvidenceRetriever",
    "MarketingRequest",
    "OutcomeRepository",
    "SQLITE_DATABASES",
    "ScopeRepository",
    "SecondaryMetricsRepository",
    "ValidationReport",
    "VideoSegmentRepository",
    "load_marketing_requests",
    "load_marketing_requests_df",
    "retrieve_case_evidence",
    "validate_case_evidence",
]
