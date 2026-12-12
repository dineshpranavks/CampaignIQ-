"""Deterministic, risk-aware budget allocation engine independent of LLM claims."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class AllocationCandidate:
    """Eligible, guardrail-checked candidate for budget allocation."""

    ad_id: str
    scope_id: str
    eligible_scope: bool
    scope_cap_usd: float
    ad_cap_usd: float
    historical_spend_usd: float
    historical_outcomes: int | None
    primary_value: float | int | None
    primary_status: str
    secondary_status: str
    meets_limit: bool | None
    is_indivisible: bool = False
    contribution_usd: float | None = None


@dataclass
class AllocationPlan:
    """Result of deterministic budget optimization."""

    allocations: list[dict[str, Any]]
    unallocated_budget_usd: float | int
    methodology: str
    excluded_reasons: list[str] = field(default_factory=list)


def _clean_num(val: float) -> int | float:
    if abs(val - round(val)) < 1e-6:
        return int(round(val))
    return round(val, 2)


def allocate_budget(
    budget_usd: float,
    objective: str,
    candidates: list[AllocationCandidate],
) -> AllocationPlan:
    """Allocate budget across eligible, guardrail-compliant candidates.

    Uses exact discrete selection for indivisible/full-budget block quotes, and
    optimal greedy marginal-efficiency ranking (outcomes per dollar) for divisible
    capped scopes. Leaves unsupported or unprofitable budget unallocated.
    """
    if budget_usd <= 0:
        return AllocationPlan(
            allocations=[],
            unallocated_budget_usd=0,
            methodology="zero_budget",
            excluded_reasons=["Available request budget is $0."],
        )

    excluded: list[str] = []
    viable: list[AllocationCandidate] = []

    for c in candidates:
        if not c.eligible_scope:
            excluded.append(f"{c.ad_id}/{c.scope_id}: ineligible scope.")
            continue
        if c.scope_cap_usd <= 0 or c.ad_cap_usd <= 0:
            excluded.append(f"{c.ad_id}/{c.scope_id}: zero spend cap.")
            continue
        if c.primary_status not in ("confirmed", "projected") or c.historical_outcomes is None:
            excluded.append(f"{c.ad_id}/{c.scope_id}: primary outcome {c.primary_status}.")
            continue
        if c.secondary_status != "confirmed" or c.meets_limit is not True:
            excluded.append(f"{c.ad_id}/{c.scope_id}: secondary guardrail {c.secondary_status} (meets={c.meets_limit}).")
            continue
        if objective == "cost_per_outcome" and c.historical_outcomes <= 0:
            excluded.append(f"{c.ad_id}/{c.scope_id}: zero qualifying outcomes.")
            continue
        if objective == "net_value" and (c.primary_value is None or float(c.primary_value) <= 0):
            excluded.append(f"{c.ad_id}/{c.scope_id}: non-positive net_value ({c.primary_value}).")
            continue
        viable.append(c)

    if not viable:
        return AllocationPlan(
            allocations=[],
            unallocated_budget_usd=_clean_num(budget_usd),
            methodology="no_viable_candidates",
            excluded_reasons=excluded,
        )

    has_indivisible = any(c.is_indivisible or c.contribution_usd is not None for c in viable)
    allocations: list[dict[str, Any]] = []

    if has_indivisible:
        block_options = []
        for c in viable:
            block_cost = c.ad_cap_usd if math.isfinite(c.ad_cap_usd) else c.scope_cap_usd
            if block_cost <= min(budget_usd, c.scope_cap_usd):
                eff = (c.historical_outcomes / c.historical_spend_usd) if c.historical_spend_usd > 0 else 0.0
                score = float(c.primary_value) if c.primary_value is not None else -1e9
                block_options.append((score, eff, c.ad_id, c.scope_id, block_cost))
            else:
                excluded.append(f"{c.ad_id}/{c.scope_id}: indivisible block ${block_cost} exceeds budget/cap.")

        if block_options:
            block_options.sort(key=lambda x: (-x[0], -x[1], x[2], x[3]))
            best = block_options[0]
            allocations.append(
                {
                    "ad_variant_id": best[2],
                    "scope": {"scope_id": best[3]},
                    "allocation_usd": _clean_num(best[4]),
                }
            )
        methodology = "discrete_single_block"
    else:
        ranked = sorted(
            viable,
            key=lambda c: (
                -(c.historical_outcomes / c.historical_spend_usd if c.historical_spend_usd > 0 else 0.0),
                -(c.historical_outcomes or 0),
                c.ad_id,
                c.scope_id,
            ),
        )
        rem_budget = float(budget_usd)
        scope_rem: dict[str, float] = {}
        for c in ranked:
            if c.scope_id not in scope_rem:
                scope_rem[c.scope_id] = float(c.scope_cap_usd)
            avail = min(rem_budget, scope_rem[c.scope_id], float(c.ad_cap_usd))
            if avail > 1e-6:
                amt = _clean_num(avail)
                allocations.append(
                    {
                        "ad_variant_id": c.ad_id,
                        "scope": {"scope_id": c.scope_id},
                        "allocation_usd": amt,
                    }
                )
                rem_budget -= float(amt)
                scope_rem[c.scope_id] -= float(amt)
        methodology = "greedy_marginal_efficiency"

    spent = sum(float(a["allocation_usd"]) for a in allocations)
    unalloc = _clean_num(max(0.0, float(budget_usd) - spent))
    return AllocationPlan(
        allocations=allocations,
        unallocated_budget_usd=unalloc,
        methodology=methodology,
        excluded_reasons=excluded,
    )
