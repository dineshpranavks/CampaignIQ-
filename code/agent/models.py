"""Pydantic v2 structured output models matching the output.csv contract."""

from __future__ import annotations

import json
from typing import Any, Literal

from pydantic import BaseModel, Field


class ScopeRef(BaseModel):
    scope_id: str


class AllocationItem(BaseModel):
    ad_variant_id: str
    scope: ScopeRef
    allocation_usd: float | int = Field(gt=0)


class PrimaryMetricReport(BaseModel):
    name: str
    value: float | int | None
    unit: str
    status: Literal["confirmed", "pending", "unavailable", "partial_window", "projected"]


class SecondaryMetricReport(BaseModel):
    name: str
    value: float | int | None
    unit: str
    status: Literal["confirmed", "pending", "unavailable", "partial_window", "projected"]
    operator: Literal["<=", ">="]
    limit: float | int
    meets_limit: bool | None


class DecisionMetricItem(BaseModel):
    ad_variant_id: str
    scope: ScopeRef
    spend_usd: float | int | None = None
    qualifying_outcomes: int | None = None
    primary: PrimaryMetricReport
    secondary: SecondaryMetricReport


class CreativeRecommendationItem(BaseModel):
    ad_variant_id: str | None = None
    element: str
    reference: str | None = None
    proposed_change: str
    reason: str | None = None
    source_id: str | None = None


class ComparisonItem(BaseModel):
    status: Literal["analyzed", "proposed"]
    comparison_id: str | None = None
    arms: list[str]
    varied: list[str]
    held_fixed: list[str]
    finding: str | None = None
    decision_rule: str | None = None
    estimated_cost_usd: float | int | None = None
    available_for_test_usd: float | int | None = None
    fits_budget: bool | None = None
    fits_deadline: bool | None = None


class EvidenceRefItem(BaseModel):
    source_id: str
    detail: str


class CampaignDecisionOutput(BaseModel):
    """Validated final campaign plan for a single marketing request."""

    case_id: str
    allocations: list[AllocationItem] = Field(default_factory=list)
    unallocated_budget_usd: float | int = Field(ge=0)
    decision_metrics: list[DecisionMetricItem] = Field(default_factory=list)
    creative_recommendations: list[CreativeRecommendationItem] = Field(default_factory=list)
    comparisons: list[ComparisonItem] = Field(default_factory=list)
    evidence_refs: list[EvidenceRefItem] = Field(default_factory=list)
    rationale: str = Field(min_length=1)

    def to_csv_row(self) -> dict[str, Any]:
        """Serialize to the exact 8-column output.csv dictionary."""
        return {
            "case_id": self.case_id,
            "allocations_json": json.dumps(
                [a.model_dump() for a in self.allocations], ensure_ascii=False
            ),
            "unallocated_budget_usd": self.unallocated_budget_usd,
            "decision_metrics_json": json.dumps(
                [d.model_dump(exclude_none=False) for d in self.decision_metrics],
                ensure_ascii=False,
            ),
            "creative_recommendations_json": json.dumps(
                [c.model_dump(exclude_none=True) for c in self.creative_recommendations],
                ensure_ascii=False,
            ),
            "comparisons_json": json.dumps(
                [cmp.model_dump(exclude_none=True) for cmp in self.comparisons],
                ensure_ascii=False,
            ),
            "evidence_refs_json": json.dumps(
                [e.model_dump() for e in self.evidence_refs], ensure_ascii=False
            ),
            "rationale": self.rationale,
        }
