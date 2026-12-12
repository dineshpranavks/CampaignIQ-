# Budget Allocation & Decision Validation Engine (Stage 6)

## 1. Constraints Modeled

- **Total Client Budget**: `sum(allocations) + unallocated_budget_usd == budget_usd`.
- **Scope Eligibility & Caps**: Only `case_scopes.eligible == 1` scopes are funded, bounded by `case_scopes.max_spend_usd`.
- **Active Ad Limits**: Only `ad_limits` with `reported_on <= as_of AND effective_on <= as_of` apply (latest `effective_on` wins), bounding per-ad spend (`max_spend_usd`) and encoding indivisible block quotes or per-order contribution terms.
- **Primary Objective & Secondary Guardrail**: Optimizes `cost_per_outcome`, `max_confirmed_outcomes`, or `net_value` while strictly requiring `secondary.status == "confirmed"` and `secondary.meets_limit is True`.

---

## 2. Optimization Methodology

1. **Divisible Capped Scopes (`greedy_marginal_efficiency`)**:
   - Under linear returns per dollar and separable scope/ad caps, ranking viable candidates by marginal efficiency (`outcomes / spend_usd`) and allocating `min(rem_budget, scope_rem, ad_cap)` is mathematically optimal (fractional knapsack) without requiring an external LP/MILP solver.
2. **Indivisible / Full-Budget Alternatives (`discrete_single_block`)**:
   - When `ad_limits.reason` specifies an indivisible block (`No partial placement`) or per-ad contribution terms, `allocate_budget` evaluates all complete blocks fitting within `min(budget_usd, scope_cap_usd)` and selects the single highest-scoring viable block (or leaves budget unallocated if none is profitable).
3. **Risk-Aware Unallocation**:
   - Pending outcomes/secondary reports, failing guardrails, zero outcomes, and negative `net_value` are excluded prior to optimization, leaving unsupported dollars in `unallocated_budget_usd`.

---

## 3. Independent Validation & Revision Example

1. **Generate**: `allocate_budget(120.0, "cost_per_outcome", [c1, c2])` produces `[{"ad_variant_id": "ad_fast", "scope": {"scope_id": "s1"}, "allocation_usd": 40}, {"ad_variant_id": "ad_slow", "scope": {"scope_id": "s2"}, "allocation_usd": 50}]` with `unallocated_budget_usd = 30`.
2. **Validate (`validate_decision_plan`)**: If an LLM or upstream step appends an invalid allocation (e.g., `$10` to an ineligible scope or guardrail-failing ad), `validate_decision_plan` returns `is_valid=False` with explicit error strings (`Scope ... is ineligible or unknown.`, `Budget reconciliation mismatch...`).
3. **Revise**: The agent's `revise_decision` node strips non-compliant allocations, recomputes `unallocated_budget_usd = budget_usd - sum(valid_allocations)`, and loops back to `validate_decision` until `is_valid=True` (or `max_revisions=2` is reached).
