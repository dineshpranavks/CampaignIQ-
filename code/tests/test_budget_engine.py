"""Unit tests for Stage 6 budget allocation and decision validation engine."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
CODE_DIR = TESTS_DIR.parent
if str(CODE_DIR) not in sys.path:
    sys.path.insert(0, str(CODE_DIR))

from services.allocation import AllocationCandidate, allocate_budget  # noqa: E402
from services.validation import validate_decision_plan  # noqa: E402


def _cand(
    ad_id: str = "ad_1",
    scope_id: str = "s1",
    eligible: bool = True,
    scope_cap: float = 100.0,
    ad_cap: float = 100.0,
    spend: float = 50.0,
    outcomes: int | None = 10,
    prim_val: float | None = 5.0,
    prim_status: str = "confirmed",
    sec_status: str = "confirmed",
    meets: bool | None = True,
    indivisible: bool = False,
) -> AllocationCandidate:
    return AllocationCandidate(
        ad_id=ad_id,
        scope_id=scope_id,
        eligible_scope=eligible,
        scope_cap_usd=scope_cap,
        ad_cap_usd=ad_cap,
        historical_spend_usd=spend,
        historical_outcomes=outcomes,
        primary_value=prim_val,
        primary_status=prim_status,
        secondary_status=sec_status,
        meets_limit=meets,
        is_indivisible=indivisible,
    )


class TestAllocationEngine(unittest.TestCase):
    def test_zero_budget_and_entirely_unallocated_on_insufficient_evidence(self) -> None:
        p0 = allocate_budget(0.0, "cost_per_outcome", [_cand()])
        self.assertEqual(p0.allocations, [])
        self.assertEqual(p0.unallocated_budget_usd, 0)

        # Pending secondary or failing guardrail leaves entire budget unallocated
        p_pend = allocate_budget(
            150.0,
            "cost_per_outcome",
            [_cand(sec_status="pending", meets=None), _cand(ad_id="ad_2", meets=False)],
        )
        self.assertEqual(p_pend.allocations, [])
        self.assertEqual(p_pend.unallocated_budget_usd, 150)

        # Unprofitable net_value leaves entire budget unallocated
        p_neg = allocate_budget(125.0, "net_value", [_cand(prim_val=-15.0)])
        self.assertEqual(p_neg.allocations, [])
        self.assertEqual(p_neg.unallocated_budget_usd, 125)

    def test_partial_allocation_respects_caps_and_efficiency(self) -> None:
        c1 = _cand(ad_id="ad_fast", scope_id="s1", scope_cap=60.0, ad_cap=40.0, spend=50.0, outcomes=20, prim_val=2.5)
        c2 = _cand(ad_id="ad_slow", scope_id="s2", scope_cap=50.0, ad_cap=50.0, spend=50.0, outcomes=10, prim_val=5.0)
        plan = allocate_budget(120.0, "cost_per_outcome", [c2, c1])
        self.assertEqual(len(plan.allocations), 2)
        self.assertEqual(plan.allocations[0]["ad_variant_id"], "ad_fast")
        self.assertEqual(plan.allocations[0]["allocation_usd"], 40)
        self.assertEqual(plan.allocations[1]["allocation_usd"], 50)
        self.assertEqual(plan.unallocated_budget_usd, 30)

    def test_indivisible_block_booking(self) -> None:
        b1 = _cand(ad_id="ad_big", scope_id="s1", scope_cap=160.0, ad_cap=150.0, spend=60.0, outcomes=30, prim_val=75, indivisible=True)
        b2 = _cand(ad_id="ad_small", scope_id="s1", scope_cap=160.0, ad_cap=70.0, spend=50.0, outcomes=20, prim_val=28, indivisible=True)
        # Budget 100 cannot fit $150 indivisible block, so picks $70 block
        plan = allocate_budget(100.0, "max_confirmed_outcomes", [b1, b2])
        self.assertEqual(len(plan.allocations), 1)
        self.assertEqual(plan.allocations[0]["ad_variant_id"], "ad_small")
        self.assertEqual(plan.allocations[0]["allocation_usd"], 70)
        self.assertEqual(plan.unallocated_budget_usd, 30)


class TestValidationEngine(unittest.TestCase):
    def setUp(self) -> None:
        self.req = {"budget_usd": 100.0, "objective": "cost_per_outcome"}
        self.dm = [
            {
                "ad_variant_id": "ad_1",
                "scope": {"scope_id": "s1"},
                "primary": {"name": "cost_per_outcome", "value": 5.0, "unit": "USD", "status": "confirmed"},
                "secondary": {"name": "ret", "value": 4.0, "unit": "percent", "status": "confirmed", "operator": "<=", "limit": 10, "meets_limit": True},
            },
            {
                "ad_variant_id": "ad_bad_sec",
                "scope": {"scope_id": "s1"},
                "primary": {"name": "cost_per_outcome", "value": 3.0, "unit": "USD", "status": "confirmed"},
                "secondary": {"name": "ret", "value": 15.0, "unit": "percent", "status": "confirmed", "operator": "<=", "limit": 10, "meets_limit": False},
            },
        ]
        self.refs = [{"source_id": "case_1", "detail": "Request details"}]

    def test_catches_over_allocation_invalid_ad_scope_and_guardrail_violations(self) -> None:
        # Over-allocation
        r_over = validate_decision_plan(
            self.req,
            [{"ad_variant_id": "ad_1", "scope": {"scope_id": "s1"}, "allocation_usd": 120}],
            0,
            self.dm,
            self.refs,
            {"s1": 150.0},
            valid_ads={"ad_1", "ad_bad_sec"},
        )
        self.assertFalse(r_over.is_valid)
        self.assertTrue(any("reconciliation" in e.lower() for e in r_over.errors))

        # Invalid ad
        r_ad = validate_decision_plan(
            self.req,
            [{"ad_variant_id": "ad_unknown", "scope": {"scope_id": "s1"}, "allocation_usd": 50}],
            50,
            self.dm,
            self.refs,
            {"s1": 100.0},
            valid_ads={"ad_1"},
        )
        self.assertFalse(r_ad.is_valid)
        self.assertTrue(any("invalid or unknown advertisement" in e.lower() for e in r_ad.errors))

        # Ineligible scope & scope cap violation
        r_scope = validate_decision_plan(
            self.req,
            [{"ad_variant_id": "ad_1", "scope": {"scope_id": "s_inelig"}, "allocation_usd": 50}],
            50,
            self.dm,
            self.refs,
            {"s1": 100.0},
        )
        self.assertFalse(r_scope.is_valid)
        self.assertTrue(any("ineligible" in e.lower() for e in r_scope.errors))

        # Guardrail violation
        r_guard = validate_decision_plan(
            self.req,
            [{"ad_variant_id": "ad_bad_sec", "scope": {"scope_id": "s1"}, "allocation_usd": 50}],
            50,
            self.dm,
            self.refs,
            {"s1": 100.0},
            active_ad_limits={("s1", "ad_bad_sec"): 60.0},
        )
        self.assertFalse(r_guard.is_valid)
        self.assertTrue(any("guardrail" in e.lower() for e in r_guard.errors))


if __name__ == "__main__":
    unittest.main()
