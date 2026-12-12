"""Tests for Stage 5 LangGraph-style marketing decision agent."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
CODE_DIR = TESTS_DIR.parent
DATASET_DIR = CODE_DIR.parent / "dataset"

if str(CODE_DIR) not in sys.path:
    sys.path.insert(0, str(CODE_DIR))

from agent.graph import run_agent_on_request  # noqa: E402
from agent.llm import LLMConfig, LLMProvider, LLMResult  # noqa: E402
from agent.models import AllocationItem, ScopeRef  # noqa: E402
from agent.nodes import AgentNodes  # noqa: E402
from agent.state import AgentState  # noqa: E402
from agent.tools import AgentToolbelt  # noqa: E402
from data import load_marketing_requests  # noqa: E402


class TestMarketingDecisionAgent(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.samples = {
            r.case_id: r.to_dict()
            for r in load_marketing_requests(DATASET_DIR / "sample_marketing_requests.csv")
        }

    def test_sample_cases_end_to_end(self) -> None:
        for cid in ("case_01", "case_03", "case_12", "case_32", "case_636"):
            state = run_agent_on_request(self.samples[cid], DATASET_DIR)
            self.assertEqual(state.validation_errors, [], f"Validation errors on {cid}")
            self.assertIsNotNone(state.proposed_decision)
            self.assertIsNotNone(state.final_output)
            self.assertGreaterEqual(len(state.trace_log), 9)
            self.assertEqual(state.final_output["case_id"], cid)

    def test_insufficient_evidence_case_13_unallocated(self) -> None:
        state = run_agent_on_request(self.samples["case_13"], DATASET_DIR)
        self.assertEqual(state.validation_errors, [])
        self.assertIsNotNone(state.proposed_decision)
        self.assertEqual(len(state.proposed_decision.allocations), 0)
        self.assertEqual(state.proposed_decision.unallocated_budget_usd, 200.0)

    def test_llm_provider_integration_and_token_tracking(self) -> None:
        def fake_llm(_sys: str, _usr: str) -> LLMResult:
            return LLMResult(
                text="Grounded rationale from mock LLM.",
                input_tokens=120,
                output_tokens=25,
                provider="mock",
                model="mock-1",
            )

        llm = LLMProvider(config=LLMConfig(provider="mock", model="mock-1"), custom_invoke=fake_llm)
        state = run_agent_on_request(self.samples["case_01"], DATASET_DIR, llm=llm)
        self.assertEqual(state.token_usage.calls, 1)
        self.assertEqual(state.token_usage.input_tokens, 120)
        self.assertEqual(state.token_usage.output_tokens, 25)
        self.assertEqual(state.final_output["rationale"], "Grounded rationale from mock LLM.")

    def test_validation_and_revision_loop(self) -> None:
        toolbelt = AgentToolbelt(DATASET_DIR)
        try:
            nodes = AgentNodes(toolbelt, LLMProvider())
            st = AgentState(request=self.samples["case_01"])
            st = nodes.understand_request(st)
            st = nodes.retrieve_relevant_evidence(st)
            st = nodes.generate_recommendations(st)
            # Inject an invalid allocation to an ineligible scope
            assert st.proposed_decision is not None
            st.proposed_decision.allocations.append(
                AllocationItem(
                    ad_variant_id="ad_999",
                    scope=ScopeRef(scope_id="ineligible_scope"),
                    allocation_usd=10,
                )
            )
            st = nodes.validate_decision(st)
            self.assertGreater(len(st.validation_errors), 0)
            st = nodes.revise_decision(st)
            st = nodes.validate_decision(st)
            self.assertEqual(st.validation_errors, [])
            self.assertEqual(st.revision_count, 1)
        finally:
            toolbelt.close()


if __name__ == "__main__":
    unittest.main()
