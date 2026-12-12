"""Specialized repository-backed tools exposed to the marketing decision agent."""

from __future__ import annotations

import sys
from dataclasses import asdict
from pathlib import Path
from typing import Any

_CODE_DIR = Path(__file__).resolve().parent.parent
if str(_CODE_DIR) not in sys.path:
    sys.path.insert(0, str(_CODE_DIR))

from agent.models import CampaignDecisionOutput
from data import CaseEvidence, EvidenceRetriever
from services import (
    analyze_ab_test,
    analyze_delivery_pair,
    compare_ads,
    interpret_objective_and_guardrail,
    validate_decision_plan,
)
from tools.creative_tools import VisionAnalyzer, analyze_case_creatives
from tools.dataset_tools import DatasetStore


class AgentToolbelt:
    """Exposes grounded data, analytics, creative, and validation tools."""

    def __init__(self, dataset_dir: str | Path, vision_analyzer: VisionAnalyzer | None = None):
        self.dataset_dir = Path(dataset_dir)
        self.retriever = EvidenceRetriever(self.dataset_dir)
        self.store = DatasetStore(self.dataset_dir)
        self.vision_analyzer = vision_analyzer or VisionAnalyzer()

    def close(self) -> None:
        self.retriever.close()

    def get_client_brief(self, campaign_id: str) -> dict[str, Any]:
        return self.retriever.campaigns.get_brief(campaign_id)

    def retrieve_evidence(self, request: dict[str, Any]) -> CaseEvidence:
        return self.retriever.retrieve(request)

    def get_campaign_performance(self, evidence: CaseEvidence) -> list[dict[str, Any]]:
        """Analyze all (ad_id, scope_id) pairs across the case's scopes."""
        req = evidence.request
        results = []
        active_limits = self.store.get_active_ad_limits(
            [str(s["scope_id"]) for s in evidence.eligible_scopes + evidence.ineligible_scopes],
            str(req["as_of"]),
        )
        for sc in evidence.eligible_scopes + evidence.ineligible_scopes:
            sid = str(sc["scope_id"])
            is_elig = sc.get("eligible") == 1
            sc_delivs = [d for d in evidence.deliveries if str(d["scope_id"]) == sid]
            by_ad: dict[str, list[dict[str, Any]]] = {}
            for d in sc_delivs:
                by_ad.setdefault(str(d["ad_id"]), []).append(d)
            for aid, dlist in sorted(by_ad.items()):
                al = active_limits.get((sid, aid))
                perf = analyze_delivery_pair(
                    ad_id=aid,
                    scope_id=sid,
                    deliveries=dlist,
                    outcomes_map=evidence.latest_outcomes,
                    secondary_map=evidence.latest_secondary,
                    request=req,
                    contribution_usd=al.contribution_usd if al else None,
                    quoted_budget_usd=al.max_spend_usd if al else None,
                    is_indivisible=al.is_indivisible if al else False,
                )
                d = asdict(perf)
                d["eligible_scope"] = is_elig
                d["scope_max_spend_usd"] = sc.get("max_spend_usd")
                d["ad_limit"] = asdict(al) if al else None
                results.append(d)
        return results

    def get_ad_performance(
        self, evidence: CaseEvidence, ad_id: str
    ) -> list[dict[str, Any]]:
        return [p for p in self.get_campaign_performance(evidence) if p["ad_id"] == ad_id]

    def get_market_performance(
        self, evidence: CaseEvidence, scope_id: str
    ) -> list[dict[str, Any]]:
        return [p for p in self.get_campaign_performance(evidence) if p["scope_id"] == scope_id]

    def inspect_creative(
        self, evidence: CaseEvidence, target_ad_ids: set[str] | None = None
    ) -> dict[str, Any]:
        report = analyze_case_creatives(
            evidence,
            self.dataset_dir,
            vision_analyzer=self.vision_analyzer,
            target_ad_ids=target_ad_ids,
        )
        return {
            "metadata": {k: asdict(v) for k, v in report.metadata.items()},
            "visual_inspections": {k: asdict(v) for k, v in report.visual_inspections.items()},
            "video_analyses": {k: asdict(v) for k, v in report.video_analyses.items()},
            "comparisons": [asdict(c) for c in report.comparisons],
            "recommendations": [asdict(r) for r in report.recommendations],
            "limitations": report.limitations,
        }

    def compare_advertisements(self, evidence: CaseEvidence) -> list[dict[str, Any]]:
        """Analyze all completed A/B tests in the evidence bundle."""
        if not evidence.ab_tests:
            return []
        delivs_by_id = {str(d["delivery_id"]): d for d in evidence.deliveries}
        by_comp: dict[str, list[dict[str, Any]]] = {}
        for row in evidence.ab_tests:
            by_comp.setdefault(str(row["comparison_id"]), []).append(row)
        out = []
        for comp_id, rows in sorted(by_comp.items()):
            res = analyze_ab_test(
                comp_id,
                rows,
                delivs_by_id,
                evidence.latest_outcomes,
                evidence.latest_secondary,
                evidence.request,
            )
            out.append(asdict(res))
        return out

    def calculate_metrics(self, request: dict[str, Any]) -> dict[str, Any]:
        return interpret_objective_and_guardrail(request)

    def validate_budget_plan(
        self, decision: CampaignDecisionOutput, evidence: CaseEvidence
    ) -> list[str]:
        """Validate allocations against budget, eligibility, caps, and secondary guardrails."""
        budget = float(evidence.request["budget_usd"])
        elig_map = {
            str(s["scope_id"]): float(
                s.get("max_spend_usd") if s.get("max_spend_usd") is not None else budget
            )
            for s in evidence.eligible_scopes
        }
        active_limits = {
            k: float(v["max_spend_usd"])
            for k, v in evidence.active_ad_limits.items()
            if v.get("max_spend_usd") is not None
        }
        valid_ads = {str(a["ad_id"]) for a in evidence.campaign_ads}
        res = validate_decision_plan(
            request=evidence.request,
            allocations=[a.model_dump() for a in decision.allocations],
            unallocated_budget_usd=decision.unallocated_budget_usd,
            decision_metrics=[d.model_dump() for d in decision.decision_metrics],
            evidence_refs=[e.model_dump() for e in decision.evidence_refs],
            eligible_scopes=elig_map,
            active_ad_limits=active_limits,
            valid_ads=valid_ads,
        )
        return res.errors
