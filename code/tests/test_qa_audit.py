"""Comprehensive QA behavior, integration, and output-validation tests."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

import pandas as pd

TESTS_DIR = Path(__file__).resolve().parent
CODE_DIR = TESTS_DIR.parent
REPO_ROOT = CODE_DIR.parent
DATASET_DIR = REPO_ROOT / "dataset"

if str(CODE_DIR) not in sys.path:
    sys.path.insert(0, str(CODE_DIR))

from agent.graph import run_agent_on_request  # noqa: E402
from data.csv_loader import load_marketing_requests  # noqa: E402
from services.output_validator import REQUIRED_OUTPUT_COLUMNS, validate_output_csv  # noqa: E402


class TestAgentBehaviorAndBusinessRules(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.samples = {
            r.case_id: r.to_dict()
            for r in load_marketing_requests(DATASET_DIR / "sample_marketing_requests.csv")
        }
        cls.scored = {
            r.case_id: r.to_dict()
            for r in load_marketing_requests(DATASET_DIR / "marketing_requests.csv")
        }

    def test_conflicting_metrics_guardrail_overrides_cheaper_cpa(self) -> None:
        # case_01 Boston (scope_110): ad_13 is cheaper ($6) but fails 10% uninstall limit (12%);
        # ad_12 ($9, 4% uninstalls) must be selected.
        state = run_agent_on_request(self.samples["case_01"], DATASET_DIR)
        assert state.proposed_decision is not None
        boston = [a for a in state.proposed_decision.allocations if a.scope.scope_id == "scope_110"]
        self.assertEqual(len(boston), 1)
        self.assertEqual(boston[0].ad_variant_id, "ad_12")
        self.assertEqual(boston[0].allocation_usd, 55)

    def test_objectives_max_outcomes_and_net_value(self) -> None:
        s3 = run_agent_on_request(self.samples["case_03"], DATASET_DIR)
        assert s3.proposed_decision is not None
        self.assertEqual(s3.proposed_decision.allocations[0].ad_variant_id, "ad_06")

        s12 = run_agent_on_request(self.samples["case_12"], DATASET_DIR)
        assert s12.proposed_decision is not None
        alloc_map = {a.scope.scope_id: a.allocation_usd for a in s12.proposed_decision.allocations}
        self.assertEqual(alloc_map["scope_101"], 75)
        self.assertEqual(alloc_map["scope_46"], 50)

    def test_indivisible_block_and_contribution_terms(self) -> None:
        # case_54 has indivisible blocks; at most 1 block funded
        s54 = run_agent_on_request(self.scored["case_54"], DATASET_DIR)
        assert s54.proposed_decision is not None
        self.assertLessEqual(len(s54.proposed_decision.allocations), 1)
        self.assertEqual(s54.validation_errors, [])

        # case_59 has per-ad contribution terms
        s59 = run_agent_on_request(self.scored["case_59"], DATASET_DIR)
        assert s59.proposed_decision is not None
        self.assertLessEqual(len(s59.proposed_decision.allocations), 1)
        self.assertEqual(s59.validation_errors, [])

    def test_secondary_gte_operator_and_pending_guardrail(self) -> None:
        gte_cases = [r for r in self.scored.values() if r["secondary_operator"] == ">="]
        self.assertGreater(len(gte_cases), 0)
        st = run_agent_on_request(gte_cases[0], DATASET_DIR)
        self.assertEqual(st.validation_errors, [])

        # case_189 has pending secondary report on delivery_947
        st189 = run_agent_on_request(self.scored["case_189"], DATASET_DIR)
        self.assertEqual(st189.validation_errors, [])

    def test_final_output_csv_integrity(self) -> None:
        out_path = REPO_ROOT / "output.csv"
        self.assertTrue(out_path.exists(), "output.csv missing at repository root")
        df = pd.read_csv(out_path)
        self.assertEqual(list(df.columns), REQUIRED_OUTPUT_COLUMNS)
        self.assertEqual(len(df), 500)
        self.assertEqual(df["case_id"].nunique(), 500)

        summary = validate_output_csv(
            DATASET_DIR, DATASET_DIR / "marketing_requests.csv", out_path
        )
        self.assertTrue(summary.is_valid, f"Validation errors: {summary.case_errors}")


if __name__ == "__main__":
    unittest.main()
