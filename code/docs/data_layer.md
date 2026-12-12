# Data Engineering & Evidence Retrieval Layer (Stage 2)

## 1. Architecture Overview

The data access layer under `code/data/` provides read-only, cutoff-safe ingestion and unified evidence retrieval for all 30 campaigns and 500 scored requests:

- `code/data/csv_loader.py`: Validates and loads `marketing_requests.csv` and `sample_marketing_requests.csv` into immutable `MarketingRequest` dataclasses.
- `code/data/db.py`: `DatabaseManager` manages cached, read-only (`?mode=ro`) SQLite connections across all 8 databases with parameterized SQL helpers.
- `code/data/repositories.py`: Entity-specific repositories (`CampaignRepository`, `AdvertisementRepository`, `ScopeRepository`, `DeliveryRepository`, `OutcomeRepository`, `SecondaryMetricsRepository`, `AdLimitRepository`, `ABTestRepository`, `VideoSegmentRepository`).
- `code/data/validator.py`: `validate_case_evidence` checks identifier integrity, foreign-key references, temporal consistency (`reported_on <= as_of`, `effective_on <= as_of`, `settles_on >= reported_on`), numeric bounds, and missing media/reports.
- `code/data/evidence.py`: `EvidenceRetriever` and `retrieve_case_evidence` assemble a complete `CaseEvidence` bundle for any `MarketingRequest`.

---

## 2. Temporal Correctness & Snapshot Resolution

Every repository enforces `as_of` cutoff filtering at the SQL query level:
- **Deliveries**: `delivery_date <= as_of`
- **Outcome & Secondary Reports**: `reported_on <= as_of`, ordered by `(reported_on, report_id)` so the latest snapshot per `delivery_id` supersedes earlier cumulative snapshots (or flags pending cohorts where `count IS NULL` / `numerator IS NULL`).
- **Ad Limits**: `reported_on <= as_of AND effective_on <= as_of`, ordered by `(effective_on, reported_on, limit_id)` so signed/updated limits supersede provisional ones while future releases are excluded.
- **A/B Tests & Video Segments**: `reported_on <= as_of`.

---

## 3. Retrieval Flow

1. Load requests via `load_marketing_requests(csv_path)`.
2. For each request, `EvidenceRetriever.retrieve(req)`:
   - Fetches campaign brief markdown (`CampaignRepository.get_brief`).
   - Fetches `case_scopes` (`ScopeRepository.get_by_case`) and partitions eligible (`eligible == 1`) vs ineligible scopes.
   - Fetches `ads` (`AdvertisementRepository.get_by_campaign`) and checks `media_path` existence on disk.
   - Fetches `delivery_report` rows for the case's `scope_id`s on or before `as_of`.
   - Fetches latest and historical `outcome_reports` and `secondary_reports` for those `delivery_id`s.
   - Resolves active `ad_limits` per `(scope_id, ad_id)`.
   - Fetches completed `ab_tests` and `video_segment_metrics` linked to those `delivery_id`s.
   - Runs `validate_case_evidence(...)` and returns `CaseEvidence`.

---

## 4. Usage Example (For Stage 3)

```python
from pathlib import Path
from data import EvidenceRetriever, load_marketing_requests

dataset_dir = Path("dataset")
requests = load_marketing_requests(dataset_dir / "marketing_requests.csv")

with EvidenceRetriever(dataset_dir) as retriever:
    for req in requests[:5]:
        ev = retriever.retrieve(req)
        assert ev.validation.is_valid
        print(req.case_id, len(ev.eligible_scopes), len(ev.deliveries), len(ev.ab_tests))
```

---

## 5. Verification

Run the test suite from the repository root:

```bash
python -m unittest discover -s code/tests -v
```

All **13 tests** in `code/tests/test_data_layer.py` pass, including full validation across all 500 requests in `dataset/marketing_requests.csv`.
