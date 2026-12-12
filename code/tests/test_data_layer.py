"""Tests for CSV loader, SQLite DB manager, repositories, cutoff filtering, and evidence retrieval."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
CODE_DIR = TESTS_DIR.parent
DATASET_DIR = CODE_DIR.parent / "dataset"

if str(CODE_DIR) not in sys.path:
    sys.path.insert(0, str(CODE_DIR))

from data.csv_loader import (  # noqa: E402
    CSVValidationError,
    load_marketing_requests,
    load_marketing_requests_df,
)
from data.db import DatabaseConnectionError, DatabaseManager, SQLITE_DATABASES  # noqa: E402
from data.evidence import EvidenceRetriever, retrieve_case_evidence  # noqa: E402
from data.repositories import (  # noqa: E402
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


class TestCSVLoader(unittest.TestCase):
    def test_load_scored_and_sample_csvs(self) -> None:
        scored = load_marketing_requests(DATASET_DIR / "marketing_requests.csv")
        sample = load_marketing_requests(DATASET_DIR / "sample_marketing_requests.csv")
        self.assertEqual(len(scored), 500)
        self.assertEqual(len(sample), 37)
        self.assertEqual(sample[0].case_id, "case_01")
        self.assertEqual(sample[0].as_of, "2026-06-05")
        self.assertIsNone(sample[0].outcome_value_usd)

    def test_missing_column_raises(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bad_csv = Path(tmp) / "bad.csv"
            bad_csv.write_text("case_id,campaign_id\ncase_1,campaign_01\n", encoding="utf-8")
            with self.assertRaises(CSVValidationError):
                load_marketing_requests_df(bad_csv)

    def test_duplicate_case_id_raises(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bad_csv = Path(tmp) / "dup.csv"
            header = (
                "case_id,campaign_id,question,as_of,decision_deadline,budget_usd,objective,"
                "success_event,outcome_value_usd,incentive_cost_usd,secondary_metric,"
                "secondary_operator,secondary_limit_pct\n"
            )
            row = "c1,camp1,q?,2026-01-01,2026-01-02,100,cost_per_outcome,ev,,,m,<=,10\n"
            bad_csv.write_text(header + row + row, encoding="utf-8")
            with self.assertRaises(CSVValidationError):
                load_marketing_requests_df(bad_csv)


class TestDatabaseManager(unittest.TestCase):
    def test_all_databases_connect_and_cache(self) -> None:
        with DatabaseManager(DATASET_DIR) as db:
            for name in SQLITE_DATABASES:
                tables = db.list_tables(name)
                self.assertGreaterEqual(len(tables), 1)
                # Cached connection check
                self.assertIs(db.get_connection(name), db.get_connection(name))

    def test_missing_database_raises(self) -> None:
        with DatabaseManager(DATASET_DIR) as db:
            with self.assertRaises(DatabaseConnectionError):
                db.get_connection("nonexistent_db")

    def test_parameterized_query(self) -> None:
        with DatabaseManager(DATASET_DIR) as db:
            rows = db.query_rows(
                "ads", "SELECT ad_id, brand FROM ads WHERE campaign_id = ?", ("campaign_03",)
            )
            self.assertGreater(len(rows), 0)
            self.assertTrue(all("ad_id" in r for r in rows))


class TestRepositoriesAndCutoff(unittest.TestCase):
    def setUp(self) -> None:
        self.db = DatabaseManager(DATASET_DIR)

    def tearDown(self) -> None:
        self.db.close_all()

    def test_campaign_and_ads_repositories(self) -> None:
        camp_repo = CampaignRepository(DATASET_DIR)
        brief = camp_repo.get_brief("campaign_03")
        self.assertIn("campaign_03", brief["content"])

        ads_repo = AdvertisementRepository(self.db, DATASET_DIR)
        ads = ads_repo.get_by_campaign("campaign_03")
        self.assertGreater(len(ads), 0)
        self.assertTrue(any(a["ad_source"] == "campaign" for a in ads))

    def test_as_of_cutoff_on_ad_limits(self) -> None:
        # case_62 has as_of=2026-10-07; scope_674/ad_135 has a 2026-10-11 row that must be excluded
        limit_repo = AdLimitRepository(self.db)
        active = limit_repo.get_active_by_scopes(["scope_674"], "2026-10-07")
        self.assertIn(("scope_674", "ad_135"), active)
        self.assertEqual(active[("scope_674", "ad_135")]["effective_on"], "2026-10-06")
        self.assertEqual(active[("scope_674", "ad_135")]["max_spend_usd"], 0.0)

    def test_latest_snapshot_supersedes_earlier_outcome(self) -> None:
        # case_54 delivery_825 has 2026-03-16 (228) and 2026-03-18 (108) before as_of=2026-03-26
        out_repo = OutcomeRepository(self.db)
        latest = out_repo.get_latest_by_delivery(
            ["delivery_825"], "retained_eligible_fold8_switcher_order", "2026-03-26"
        )
        self.assertEqual(latest["delivery_825"]["count"], 108)
        self.assertEqual(latest["delivery_825"]["reported_on"], "2026-03-18")

    def test_latest_secondary_marks_pending_when_newer(self) -> None:
        # case_189 delivery_947 has 2026-11-09 (85/98) and 2026-11-12 (None/98, settles 2026-11-18)
        sec_repo = SecondaryMetricsRepository(self.db)
        reqs = {
            r.case_id: r
            for r in load_marketing_requests(DATASET_DIR / "marketing_requests.csv")
        }
        req = reqs["case_189"]
        latest = sec_repo.get_latest_by_delivery(["delivery_947"], req.secondary_metric, req.as_of)
        self.assertIsNone(latest["delivery_947"]["numerator"])
        self.assertEqual(latest["delivery_947"]["reported_on"], "2026-11-12")

    def test_ab_tests_and_video_segments(self) -> None:
        scope_repo = ScopeRepository(self.db)
        deliv_repo = DeliveryRepository(self.db)
        ab_repo = ABTestRepository(self.db)
        vsm_repo = VideoSegmentRepository(self.db)

        scopes = scope_repo.get_by_case("case_01")
        sids = [s["scope_id"] for s in scopes]
        delivs = deliv_repo.get_by_scopes(sids, "2026-06-05")
        dids = [d["delivery_id"] for d in delivs]

        ab_rows = ab_repo.get_by_deliveries(dids, "2026-06-05")
        self.assertTrue(any(r["comparison_id"] == "ab-test_01" for r in ab_rows))

        vsm_rows = vsm_repo.get_by_deliveries(dids, "2026-06-05")
        self.assertGreater(len(vsm_rows), 0)


class TestUnifiedEvidenceRetrieval(unittest.TestCase):
    def test_retrieve_case_01_evidence(self) -> None:
        sample = load_marketing_requests(DATASET_DIR / "sample_marketing_requests.csv")
        ev = retrieve_case_evidence(sample[0], DATASET_DIR)
        self.assertEqual(ev.request["case_id"], "case_01")
        self.assertTrue(ev.validation.is_valid)
        self.assertGreater(len(ev.eligible_scopes), 0)
        self.assertGreater(len(ev.deliveries), 0)
        self.assertGreater(len(ev.ab_tests), 0)
        self.assertGreater(len(ev.video_segments), 0)

    def test_retrieve_all_500_scored_cases_valid(self) -> None:
        scored = load_marketing_requests(DATASET_DIR / "marketing_requests.csv")
        with EvidenceRetriever(DATASET_DIR) as retriever:
            for req in scored:
                ev = retriever.retrieve(req)
                self.assertTrue(
                    ev.validation.is_valid,
                    f"Validation failed for {req.case_id}: {ev.validation.errors}",
                )


if __name__ == "__main__":
    unittest.main()
