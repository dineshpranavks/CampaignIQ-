"""Unit tests for Stage 7 comprehensive AI agent evaluation framework."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

import pandas as pd

TESTS_DIR = Path(__file__).resolve().parent
CODE_DIR = TESTS_DIR.parent
DATASET_DIR = CODE_DIR.parent / "dataset"

if str(CODE_DIR) not in sys.path:
    sys.path.insert(0, str(CODE_DIR))

from agent.llm import LLMConfig, LLMProvider, LLMResult  # noqa: E402
from evaluation.judge import evaluate_with_judge  # noqa: E402
from evaluation.main import evaluate_case  # noqa: E402
from tools.dataset_tools import DatasetStore  # noqa: E402


class TestEvaluationFramework(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.store = DatasetStore(DATASET_DIR)
        cls.smr = pd.read_csv(DATASET_DIR / "sample_marketing_requests.csv")
        cls.so = pd.read_csv(DATASET_DIR / "sample_output.csv")

    def test_valid_sample_case_passes_with_precision_recall(self) -> None:
        req = self.smr[self.smr["case_id"] == "case_01"].iloc[0].to_dict()
        gt = self.so[self.so["case_id"] == "case_01"].iloc[0].to_dict()
        res = evaluate_case(self.store, req, gt, ground_truth_row=gt)
        self.assertEqual(res["verdict"], "PASS")
        self.assertEqual(res["ev_precision"], 1.0)
        self.assertEqual(res["ev_recall"], 1.0)
        self.assertTrue(res["allocation_match"])

    def test_failure_attribution_on_schema_and_budget_violation(self) -> None:
        req = self.smr[self.smr["case_id"] == "case_01"].iloc[0].to_dict()
        bad_schema = {"case_id": "case_01", "allocations_json": "NOT_JSON"}
        r_sch = evaluate_case(self.store, req, bad_schema)
        self.assertEqual(r_sch["verdict"], "FAIL")
        self.assertEqual(r_sch["failures"][0]["stage"], "schema")

        gt = self.so[self.so["case_id"] == "case_01"].iloc[0].to_dict()
        bad_budget = dict(gt)
        bad_budget["unallocated_budget_usd"] = 999
        r_bud = evaluate_case(self.store, req, bad_budget)
        self.assertEqual(r_bud["verdict"], "FAIL")
        self.assertTrue(r_bud["budget_violation"])
        self.assertTrue(any(f["stage"] == "constraints" for f in r_bud["failures"]))

    def test_llm_judge_and_deterministic_fallback(self) -> None:
        req = self.smr[self.smr["case_id"] == "case_01"].iloc[0].to_dict()
        gt = self.so[self.so["case_id"] == "case_01"].iloc[0].to_dict()

        def mock_judge(_sys: str, _usr: str) -> LLMResult:
            return LLMResult(
                text=json.dumps(
                    {
                        "evidence_grounding_score": 5,
                        "rationale_clarity_score": 5,
                        "recommendation_quality_score": 4,
                        "unsupported_claims_detected": False,
                        "critique": "Well grounded.",
                    }
                ),
                provider="mock",
                model="judge-1",
            )

        llm = LLMProvider(config=LLMConfig(provider="mock", model="judge-1"), custom_invoke=mock_judge)
        j_llm = evaluate_with_judge(req, gt, {"case_01", "ab-test_01"}, llm=llm)
        self.assertEqual(j_llm.mode, "llm_judge")
        self.assertEqual(j_llm.overall_score, 4.67)

        j_det = evaluate_with_judge(req, gt, {"case_01", "ab-test_01"})
        self.assertEqual(j_det.mode, "deterministic_rubric")
        self.assertGreaterEqual(j_det.overall_score, 4.0)


if __name__ == "__main__":
    unittest.main()
