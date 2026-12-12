"""Independent validation engine for campaign budget allocation plans."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class PlanValidationResult:
    """Structured validation verdict for a proposed budget plan."""

    is_valid: bool
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def validate_decision_plan(
    request: dict[str, Any],
    allocations: list[dict[str, Any]],
    unallocated_budget_usd: float | int,
    decision_metrics: list[dict[str, Any]],
    evidence_refs: list[dict[str, Any]],
    eligible_scopes: dict[str, float],
    active_ad_limits: dict[tuple[str, str], float] | None = None,
    valid_ads: set[str] | None = None,
) -> PlanValidationResult:
    """Validate budget reconciliation, limits, eligibility, guardrails, and evidence refs."""
    errors: list[str] = []
    warnings: list[str] = []

    budget = float(request["budget_usd"])
    objective = str(request["objective"])
    active_limits = active_ad_limits or {}

    if float(unallocated_budget_usd) < 0:
        errors.append(f"Negative unallocated_budget_usd: {unallocated_budget_usd}.")

    total_alloc = 0.0
    scope_totals: dict[str, float] = {}
    dm_map = {
        (str(d["ad_variant_id"]), str(d["scope"]["scope_id"])): d
        for d in decision_metrics
    }

    for alloc in allocations:
        aid = str(alloc.get("ad_variant_id") or "")
        sid = str((alloc.get("scope") or {}).get("scope_id") or "")
        amt_raw = alloc.get("allocation_usd")
        if not aid or not sid or amt_raw is None:
            errors.append(f"Malformed allocation entry: {alloc}")
            continue
        amt = float(amt_raw)
        if amt <= 0:
            errors.append(f"Allocation for {aid}/{sid} must be positive (got {amt}).")
            continue

        if valid_ads is not None and aid not in valid_ads:
            errors.append(f"Invalid or unknown advertisement {aid}.")

        if sid not in eligible_scopes:
            errors.append(f"Scope {sid} is ineligible or unknown.")
            continue

        total_alloc += amt
        scope_totals[sid] = scope_totals.get(sid, 0.0) + amt
        if scope_totals[sid] > eligible_scopes[sid] + 1e-6:
            errors.append(
                f"Scope {sid} cap exceeded: {scope_totals[sid]} > {eligible_scopes[sid]}."
            )

        if (sid, aid) in active_limits and amt > active_limits[(sid, aid)] + 1e-6:
            errors.append(
                f"Ad limit exceeded for {aid} in {sid}: {amt} > {active_limits[(sid, aid)]}."
            )

        dm = dm_map.get((aid, sid))
        if dm is None:
            errors.append(f"Missing decision_metrics entry for allocated pair {aid}/{sid}.")
            continue

        prim = dm.get("primary") or {}
        sec = dm.get("secondary") or {}
        if prim.get("status") not in ("confirmed", "projected") or prim.get("value") is None:
            errors.append(f"Allocated pair {aid}/{sid} lacks confirmed/projected primary metric.")
        if objective == "net_value" and prim.get("value") is not None and float(prim["value"]) <= 0:
            errors.append(f"Allocated pair {aid}/{sid} has non-positive net_value ({prim['value']}).")
        if sec.get("status") != "confirmed" or sec.get("meets_limit") is not True:
            errors.append(f"Allocated pair {aid}/{sid} violates or has pending secondary guardrail.")

    if abs((total_alloc + float(unallocated_budget_usd)) - budget) > 1e-4:
        errors.append(
            f"Budget reconciliation mismatch: allocated={total_alloc} + unallocated={unallocated_budget_usd} != budget={budget}."
        )

    if not evidence_refs:
        errors.append("Missing evidence_refs entries.")
    else:
        for ref in evidence_refs:
            if not ref.get("source_id") or not ref.get("detail"):
                warnings.append(f"Incomplete evidence_ref entry: {ref}")

    return PlanValidationResult(is_valid=len(errors) == 0, errors=errors, warnings=warnings)
