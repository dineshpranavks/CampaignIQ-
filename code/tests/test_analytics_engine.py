"""Unit tests for Stage 3 marketing analytics and comparison services."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
CODE_DIR = TESTS_DIR.parent
DATASET_DIR = CODE_DIR.parent / "dataset"

if str(CODE_DIR) not in sys.path:
    sys.path.insert(0, str(CODE_DIR))

from data import EvidenceRetriever, load_marketing_requests  # noqa: E402
from services import (  # noqa: E402
    analyze_ab_test,
    analyze_delivery_pair,
    analyze_time_series_trends,
    click_through_rate,
    compare_ads,
    conversion_rate,
    cost_per_click,
    cost_per_outcome,
    interpret_objective_and_guardrail,
    net_value,
    secondary_rate,
    wilson_confidence_interval,
)


class TestMetricCalculations(unittest.TestCase):
    def test_standard_metrics_and_zero_denominators(self) -> None:
        self.assertEqual(click_through_rate(50, 1000).value, 5.0)
        self.assertEqual(click_through_rate(0, 0).status, "unavailable")
        self.assertIsNone(click_through_rate(None, 100).value)
        self.assertEqual(click_through_rate(None, 100).status, "pending")

        self.assertEqual(conversion_rate(10, 50).value, 20.0)
        self.assertEqual(conversion_rate(5, 0).status, "unavailable")

        self.assertEqual(cost_per_click(100.0, 40).value, 2.5)
        self.assertEqual(cost_per_click(100.0, 0).status, "unavailable")

        self.assertEqual(cost_per_outcome(90.0, 15).value, 6.0)
        self.assertEqual(cost_per_outcome(90.0, 0).status, "unavailable")

        self.assertEqual(net_value(19, 71.0, 42.0, 0.0).value, 727.0)

    def test_secondary_rate_and_wilson_ci(self) -> None:
        sr = secondary_rate("seven_day_uninstall_rate", 3, 25)
        self.assertEqual(sr.status, "confirmed")
        self.assertEqual(sr.value, 12.0)
        self.assertIsNotNone(sr.ci_95_pct)
        self.assertLess(sr.ci_95_pct[0], 12.0)
        self.assertGreater(sr.ci_95_pct[1], 12.0)

        sr_zero = secondary_rate("rate", 0, 0)
        self.assertEqual(sr_zero.status, "unavailable")
        self.assertIsNone(wilson_confidence_interval(0, 0))

    def test_objective_and_guardrail_interpretation(self) -> None:
        interp = interpret_objective_and_guardrail(
            {
                "objective": "net_value",
                "secondary_metric": "approved_poster_share_of_qr_entries",
                "secondary_operator": ">=",
                "secondary_limit_pct": 80.0,
            }
        )
        self.assertEqual(interp["primary_direction"], "maximize")
        self.assertEqual(interp["secondary_direction"], "higher_is_better")


class TestComparisonsAndTrends(unittest.TestCase):
    def test_incompatible_scope_comparison_flagged(self) -> None:
        req = {
            "objective": "cost_per_outcome",
            "secondary_metric": "uninstall_rate",
            "secondary_operator": "<=",
            "secondary_limit_pct": 10.0,
        }
        d1 = [{"delivery_id": "d1", "delivery_date": "2026-01-01", "impressions": 1000, "clicks": 50, "spend_usd": 50.0}]
        d2 = [{"delivery_id": "d2", "delivery_date": "2026-01-02", "impressions": 1000, "clicks": 50, "spend_usd": 40.0}]
        out = {
            "d1": {"report_id": "or1", "count": 10},
            "d2": {"report_id": "or2", "count": 10},
        }
        sec = {
            "d1": {"report_id": "sr1", "numerator": 1, "denominator": 25, "window_days": 7},
            "d2": {"report_id": "sr2", "numerator": 1, "denominator": 25, "window_days": 7},
        }
        p1 = analyze_delivery_pair("ad_1", "s1", d1, out, sec, req)
        p2 = analyze_delivery_pair("ad_2", "s2", d2, out, sec, req)
        scopes = {
            "s1": {"country": "US", "region": "Boston", "platform": "Facebook", "channel": "feed", "audience": "A"},
            "s2": {"country": "US", "region": "Seattle", "platform": "Facebook", "channel": "feed", "audience": "A"},
        }
        cmp_res = compare_ads(p1, p2, scopes, "cost_per_outcome")
        self.assertFalse(cmp_res.compatible)
        self.assertIsNone(cmp_res.winner)

    def test_ab_test_insufficient_sample_and_trends(self) -> None:
        req = {
            "objective": "cost_per_outcome",
            "secondary_metric": "uninstall_rate",
            "secondary_operator": "<=",
            "secondary_limit_pct": 10.0,
        }
        ab_rows = [
            {"comparison_id": "ab1", "arm_id": "arm_01", "delivery_id": "d1", "changed_element": "copy", "held_fixed": "audience"},
            {"comparison_id": "ab1", "arm_id": "arm_02", "delivery_id": "d2", "changed_element": "copy", "held_fixed": "audience"},
        ]
        delivs = {
            "d1": {"delivery_id": "d1", "scope_id": "s1", "ad_id": "ad1", "delivery_date": "2026-01-01", "impressions": 500, "clicks": 20, "spend_usd": 30.0},
            "d2": {"delivery_id": "d2", "scope_id": "s1", "ad_id": "ad2", "delivery_date": "2026-01-02", "impressions": 500, "clicks": 20, "spend_usd": 30.0},
        }
        out = {"d1": {"report_id": "o1", "count": 5}, "d2": {"report_id": "o2", "count": 0}}
        sec = {
            "d1": {"report_id": "s1", "numerator": 1, "denominator": 10, "window_days": 7},
            "d2": {"report_id": "s2", "numerator": 2, "denominator": 10, "window_days": 7},
        }
        ab_res = analyze_ab_test("ab1", ab_rows, delivs, out, sec, req)
        self.assertEqual(ab_res.statistical_significance, "insufficient_evidence")

        trend = analyze_time_series_trends(list(delivs.values()), out, sec)
        self.assertEqual(trend.direction, "insufficient_data")
        self.assertEqual(len(trend.anomalies), 1)

    def test_repository_case_01_and_case_189(self) -> None:
        sample = {r.case_id: r for r in load_marketing_requests(DATASET_DIR / "sample_marketing_requests.csv")}
        scored = {r.case_id: r for r in load_marketing_requests(DATASET_DIR / "marketing_requests.csv")}

        with EvidenceRetriever(DATASET_DIR) as retriever:
            ev1 = retriever.retrieve(sample["case_01"])
            delivs_by_id = {d["delivery_id"]: d for d in ev1.deliveries}
            ab_res = analyze_ab_test(
                "ab-test_01", ev1.ab_tests, delivs_by_id, ev1.latest_outcomes, ev1.latest_secondary, ev1.request
            )
            self.assertEqual(len(ab_res.arms), 2)
            self.assertEqual(ab_res.arms[0].primary.value, 6.0)
            self.assertEqual(ab_res.arms[1].primary.value, 9.0)

            # case_189 has a pending secondary report at cutoff
            ev189 = retriever.retrieve(scored["case_189"])
            d947 = [d for d in ev189.deliveries if d["delivery_id"] == "delivery_947"]
            perf = analyze_delivery_pair(
                d947[0]["ad_id"],
                d947[0]["scope_id"],
                d947,
                ev189.latest_outcomes,
                ev189.latest_secondary,
                ev189.request,
            )
            self.assertEqual(perf.secondary.status, "pending")
            self.assertIsNone(perf.meets_limit)


if __name__ == "__main__":
    unittest.main()
