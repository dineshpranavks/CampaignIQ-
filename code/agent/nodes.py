"""LangGraph workflow nodes for the marketing decision AI agent."""

from __future__ import annotations

import json
from typing import Any

from agent.llm import LLMProvider
from agent.models import (
    AllocationItem,
    CampaignDecisionOutput,
    ComparisonItem,
    CreativeRecommendationItem,
    DecisionMetricItem,
    EvidenceRefItem,
)
from agent.prompts import RATIONALE_PROMPT_TEMPLATE, SYSTEM_PROMPT
from agent.state import AgentState, ToolCallTrace
from agent.tools import AgentToolbelt
from planner import plan_case


def _log_tool(state: AgentState, node: str, tool_name: str, args_summary: str, status: str = "ok") -> None:
    state.trace_log.append(
        ToolCallTrace(node=node, tool_name=tool_name, args_summary=args_summary, status=status)
    )


class AgentNodes:
    """Collection of stateful nodes for the marketing decision workflow."""

    def __init__(self, toolbelt: AgentToolbelt, llm: LLMProvider):
        self.toolbelt = toolbelt
        self.llm = llm
        self._evidence_cache: dict[str, Any] = {}

    def understand_request(self, state: AgentState) -> AgentState:
        req = state.request
        intent = self.toolbelt.calculate_metrics(req)
        q_low = str(req.get("question", "")).lower()
        intent["wants_test"] = any(k in q_low for k in ("propose", "test", "experiment", "a/b", "trial"))
        intent["wants_creative"] = any(k in q_low for k in ("video", "image", "copy", "cta", "timestamp", "opening", "creative"))
        state.parsed_intent = intent
        _log_tool(state, "understand_request", "calculate_metrics", f"case={req['case_id']}")
        return state

    def retrieve_client_requirements(self, state: AgentState) -> AgentState:
        camp_id = str(state.request["campaign_id"])
        brief = self.toolbelt.get_client_brief(camp_id)
        state.client_brief = {
            "campaign_id": camp_id,
            "title": brief.get("title"),
            "brief_path": brief.get("brief_path"),
        }
        _log_tool(state, "retrieve_client_requirements", "get_client_brief", f"campaign={camp_id}")
        return state

    def retrieve_relevant_evidence(self, state: AgentState) -> AgentState:
        cid = str(state.request["case_id"])
        ev = self.toolbelt.retrieve_evidence(state.request)
        self._evidence_cache[cid] = ev
        state.evidence_summary = {
            "eligible_scopes": len(ev.eligible_scopes),
            "ineligible_scopes": len(ev.ineligible_scopes),
            "deliveries": len(ev.deliveries),
            "ab_tests": len(ev.ab_tests),
            "video_segments": len(ev.video_segments),
            "validation_warnings": ev.validation.warnings,
        }
        ids = [str(s["scope_id"]) for s in ev.eligible_scopes] + [str(d["delivery_id"]) for d in ev.deliveries]
        state.evidence_ids = ids
        _log_tool(
            state,
            "retrieve_relevant_evidence",
            "retrieve_evidence",
            f"scopes={len(ev.eligible_scopes)} delivs={len(ev.deliveries)}",
        )
        return state

    def analyze_campaign_performance(self, state: AgentState) -> AgentState:
        cid = str(state.request["case_id"])
        ev = self._evidence_cache[cid]
        perf = self.toolbelt.get_campaign_performance(ev)
        state.performance_analysis = perf
        _log_tool(state, "analyze_campaign_performance", "get_campaign_performance", f"pairs={len(perf)}")
        return state

    def inspect_relevant_creatives(self, state: AgentState) -> AgentState:
        cid = str(state.request["case_id"])
        ev = self._evidence_cache[cid]
        creative = self.toolbelt.inspect_creative(ev)
        state.creative_analysis = creative
        _log_tool(
            state,
            "inspect_relevant_creatives",
            "inspect_creative",
            f"recs={len(creative.get('recommendations', []))}",
        )
        return state

    def compare_alternatives(self, state: AgentState) -> AgentState:
        cid = str(state.request["case_id"])
        ev = self._evidence_cache[cid]
        cmps = self.toolbelt.compare_advertisements(ev)
        state.comparisons = cmps
        _log_tool(state, "compare_alternatives", "compare_advertisements", f"ab_tests={len(cmps)}")
        return state

    def generate_recommendations(self, state: AgentState) -> AgentState:
        plan_dict = plan_case(self.toolbelt.store, state.request)
        allocs = [AllocationItem.model_validate(a) for a in json.loads(plan_dict["allocations_json"])]
        dms = [DecisionMetricItem.model_validate(d) for d in json.loads(plan_dict["decision_metrics_json"])]
        crs = [CreativeRecommendationItem.model_validate(c) for c in json.loads(plan_dict["creative_recommendations_json"])]
        cmps = [ComparisonItem.model_validate(c) for c in json.loads(plan_dict["comparisons_json"])]
        refs = [EvidenceRefItem.model_validate(r) for r in json.loads(plan_dict["evidence_refs_json"])]
        rationale = str(plan_dict["rationale"])

        # Optional LLM rationale refinement when a live provider is configured
        if self.llm.config.provider != "deterministic" or self.llm.custom_invoke is not None:
            prompt = RATIONALE_PROMPT_TEMPLATE.format(
                question=state.request["question"],
                objective=state.request["objective"],
                secondary_metric=state.request["secondary_metric"],
                secondary_operator=state.request["secondary_operator"],
                secondary_limit_pct=state.request["secondary_limit_pct"],
                allocations=plan_dict["allocations_json"],
                unallocated_budget_usd=plan_dict["unallocated_budget_usd"],
                comparisons_summary=plan_dict["comparisons_json"][:400],
            )
            llm_res = self.llm.generate_text(SYSTEM_PROMPT, prompt)
            state.token_usage.provider = llm_res.provider
            state.token_usage.model = llm_res.model
            state.token_usage.calls += 1
            state.token_usage.input_tokens += llm_res.input_tokens
            state.token_usage.output_tokens += llm_res.output_tokens
            if llm_res.error:
                state.errors.append(llm_res.error)
            elif llm_res.text:
                rationale = llm_res.text

        state.proposed_decision = CampaignDecisionOutput(
            case_id=str(state.request["case_id"]),
            allocations=allocs,
            unallocated_budget_usd=plan_dict["unallocated_budget_usd"],
            decision_metrics=dms,
            creative_recommendations=crs,
            comparisons=cmps,
            evidence_refs=refs,
            rationale=rationale,
        )
        _log_tool(state, "generate_recommendations", "plan_case", f"allocs={len(allocs)}")
        return state

    def validate_decision(self, state: AgentState) -> AgentState:
        cid = str(state.request["case_id"])
        ev = self._evidence_cache[cid]
        if state.proposed_decision is None:
            state.validation_errors = ["No proposed decision generated."]
            return state
        errors = self.toolbelt.validate_budget_plan(state.proposed_decision, ev)
        state.validation_errors = errors
        _log_tool(
            state,
            "validate_decision",
            "validate_budget_plan",
            f"errors={len(errors)}",
            status="ok" if not errors else "failed",
        )
        return state

    def revise_decision(self, state: AgentState) -> AgentState:
        """Remove invalid allocations and reconcile unallocated budget."""
        state.revision_count += 1
        if state.proposed_decision is None:
            return state
        cid = str(state.request["case_id"])
        ev = self._evidence_cache[cid]
        elig_ids = {str(s["scope_id"]) for s in ev.eligible_scopes}
        dm_map = {
            (d.ad_variant_id, d.scope.scope_id): d
            for d in state.proposed_decision.decision_metrics
        }
        valid_allocs = [
            a
            for a in state.proposed_decision.allocations
            if a.scope.scope_id in elig_ids
            and (dm := dm_map.get((a.ad_variant_id, a.scope.scope_id))) is not None
            and dm.secondary.meets_limit is True
        ]
        budget = float(state.request["budget_usd"])
        spent = sum(float(a.allocation_usd) for a in valid_allocs)
        state.proposed_decision.allocations = valid_allocs
        state.proposed_decision.unallocated_budget_usd = round(max(0.0, budget - spent), 2)
        _log_tool(
            state,
            "revise_decision",
            "reconcile_allocations",
            f"revision={state.revision_count} kept={len(valid_allocs)}",
        )
        return state

    def produce_structured_output(self, state: AgentState) -> AgentState:
        if state.proposed_decision is not None:
            state.final_output = state.proposed_decision.to_csv_row()
        _log_tool(state, "produce_structured_output", "to_csv_row", f"case={state.request['case_id']}")
        return state
