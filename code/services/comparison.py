"""Advertisement comparison and statistical A/B test analysis."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

from services.metrics import (
    MetricValue,
    PairPerformance,
    analyze_delivery_pair,
    cost_per_outcome,
    secondary_rate,
    wilson_confidence_interval,
)


@dataclass
class AdComparisonResult:
    """Structured comparison between two ad-scope performance pairs."""

    ad_a: str
    ad_b: str
    scope_a: str
    scope_b: str
    compatible: bool
    incompatibility_reasons: list[str]
    winner: str | None
    primary_diff: float | None
    secondary_diff_pct: float | None
    uncertainty_note: str
    warnings: list[str] = field(default_factory=list)


@dataclass
class ArmMetrics:
    """Pooled metrics for a single A/B test arm."""

    arm_id: str
    delivery_ids: list[str]
    spend_usd: float
    impressions: int
    clicks: int
    qualifying_outcomes: int | None
    primary: MetricValue
    secondary: MetricValue
    meets_limit: bool | None
    sample_size: int
    window_days: int | None


@dataclass
class ABTestAnalysis:
    """Statistical and business analysis of a completed A/B comparison."""

    comparison_id: str
    arms: list[ArmMetrics]
    varied: list[str]
    held_fixed: list[str]
    comparable_conditions: bool
    statistical_significance: str  # significant | not_significant | insufficient_evidence
    p_value_secondary: float | None
    finding: str
    source_ids: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _two_proportion_z_test(n1: int, d1: int, n2: int, d2: int) -> float | None:
    """Return two-sided p-value for difference between two proportions, or None if invalid."""
    if d1 <= 0 or d2 <= 0:
        return None
    p1 = n1 / d1
    p2 = n2 / d2
    p_pool = (n1 + n2) / (d1 + d2)
    se = math.sqrt(p_pool * (1.0 - p_pool) * (1.0 / d1 + 1.0 / d2))
    if se <= 0:
        return 1.0
    z = abs(p1 - p2) / se
    # Two-sided normal p-value via complementary error function
    return round(math.erfc(z / math.sqrt(2.0)), 4)


def compare_ads(
    pair_a: PairPerformance,
    pair_b: PairPerformance,
    scopes_by_id: dict[str, dict[str, Any]],
    objective: str,
) -> AdComparisonResult:
    """Compare two PairPerformance records while checking condition compatibility."""
    incompat: list[str] = []
    warnings: list[str] = []

    sc_a = scopes_by_id.get(pair_a.scope_id, {})
    sc_b = scopes_by_id.get(pair_b.scope_id, {})
    if pair_a.scope_id != pair_b.scope_id:
        for dim in ("country", "region", "platform", "channel", "audience"):
            if sc_a.get(dim) != sc_b.get(dim):
                incompat.append(f"Scope mismatch on {dim}: {sc_a.get(dim)!r} vs {sc_b.get(dim)!r}.")

    if pair_a.window_days is not None and pair_b.window_days is not None:
        if pair_a.window_days != pair_b.window_days:
            incompat.append(
                f"Observation window mismatch: {pair_a.window_days}d vs {pair_b.window_days}d."
            )

    compatible = len(incompat) == 0

    if pair_a.primary.status != "confirmed" or pair_b.primary.status != "confirmed":
        warnings.append("One or both ads do not have settled primary outcomes.")
    if pair_a.secondary.status != "confirmed" or pair_b.secondary.status != "confirmed":
        warnings.append("One or both ads do not have settled secondary metrics.")

    prim_diff = None
    if pair_a.primary.value is not None and pair_b.primary.value is not None:
        prim_diff = round(float(pair_a.primary.value) - float(pair_b.primary.value), 2)

    sec_diff = None
    if pair_a.secondary.value is not None and pair_b.secondary.value is not None:
        sec_diff = round(float(pair_a.secondary.value) - float(pair_b.secondary.value), 2)

    winner: str | None = None
    if (
        compatible
        and pair_a.primary.value is not None
        and pair_b.primary.value is not None
        and pair_a.meets_limit is not None
        and pair_b.meets_limit is not None
    ):
        a_ok = pair_a.meets_limit is True
        b_ok = pair_b.meets_limit is True
        if a_ok and not b_ok:
            winner = pair_a.ad_id
        elif b_ok and not a_ok:
            winner = pair_b.ad_id
        elif a_ok and b_ok:
            if objective == "cost_per_outcome":
                winner = pair_a.ad_id if pair_a.primary.value < pair_b.primary.value else pair_b.ad_id
            else:
                winner = pair_a.ad_id if pair_a.primary.value > pair_b.primary.value else pair_b.ad_id

    uncertainty_note = (
        f"Secondary 95% CIs: {pair_a.ad_id}={pair_a.secondary.ci_95_pct}, "
        f"{pair_b.ad_id}={pair_b.secondary.ci_95_pct}."
    )

    return AdComparisonResult(
        ad_a=pair_a.ad_id,
        ad_b=pair_b.ad_id,
        scope_a=pair_a.scope_id,
        scope_b=pair_b.scope_id,
        compatible=compatible,
        incompatibility_reasons=incompat,
        winner=winner,
        primary_diff=prim_diff,
        secondary_diff_pct=sec_diff,
        uncertainty_note=uncertainty_note,
        warnings=warnings,
    )


def analyze_ab_test(
    comparison_id: str,
    ab_rows: list[dict[str, Any]],
    deliveries_by_id: dict[str, dict[str, Any]],
    outcomes_map: dict[str, dict[str, Any]],
    secondary_map: dict[str, dict[str, Any]],
    request: dict[str, Any],
) -> ABTestAnalysis:
    """Analyze a completed A/B comparison with sample-size and uncertainty checks."""
    arms_grouped: dict[str, list[dict[str, Any]]] = {}
    for row in ab_rows:
        arms_grouped.setdefault(str(row["arm_id"]), []).append(row)

    arm_metrics: list[ArmMetrics] = []
    warnings: list[str] = []
    source_ids: list[str] = [comparison_id]

    for arm_id in sorted(arms_grouped.keys()):
        rows = arms_grouped[arm_id]
        dids = [str(r["delivery_id"]) for r in rows]
        delivs = [deliveries_by_id[d] for d in dids if d in deliveries_by_id]
        if not delivs:
            warnings.append(f"Arm {arm_id} has no matching deliveries in scope.")
            continue
        scope_id = str(delivs[0]["scope_id"])
        perf = analyze_delivery_pair(
            ad_id=str(delivs[0]["ad_id"]),
            scope_id=scope_id,
            deliveries=delivs,
            outcomes_map=outcomes_map,
            secondary_map=secondary_map,
            request=request,
        )
        source_ids.extend(perf.source_ids)
        sample_size = (
            int(perf.secondary.denominator)
            if perf.secondary.denominator is not None
            else perf.clicks
        )
        arm_metrics.append(
            ArmMetrics(
                arm_id=arm_id,
                delivery_ids=dids,
                spend_usd=perf.spend_usd,
                impressions=perf.impressions,
                clicks=perf.clicks,
                qualifying_outcomes=perf.qualifying_outcomes,
                primary=perf.primary,
                secondary=perf.secondary,
                meets_limit=perf.meets_limit,
                sample_size=sample_size,
                window_days=perf.window_days,
            )
        )

    p_val: float | None = None
    stat_sig = "insufficient_evidence"
    comparable = len(arm_metrics) >= 2

    if len(arm_metrics) >= 2:
        a1, a2 = arm_metrics[0], arm_metrics[1]
        if a1.window_days != a2.window_days and a1.window_days is not None and a2.window_days is not None:
            comparable = False
            warnings.append("Arm observation windows differ.")

        if (
            a1.secondary.status == "confirmed"
            and a2.secondary.status == "confirmed"
            and a1.secondary.numerator is not None
            and a1.secondary.denominator is not None
            and a2.secondary.numerator is not None
            and a2.secondary.denominator is not None
        ):
            n1, d1 = int(a1.secondary.numerator), int(a1.secondary.denominator)
            n2, d2 = int(a2.secondary.numerator), int(a2.secondary.denominator)
            if d1 >= 20 and d2 >= 20:
                p_val = _two_proportion_z_test(n1, d1, n2, d2)
                if p_val is not None:
                    stat_sig = "significant" if p_val < 0.05 else "not_significant"
            else:
                warnings.append(f"Sample sizes too small for z-test (d1={d1}, d2={d2}).")
        else:
            warnings.append("Pending or unavailable secondary metrics prevent significance testing.")

    varied = [str(ab_rows[-1].get("changed_element", ""))] if ab_rows else []
    held_fixed = [str(ab_rows[0].get("held_fixed", ""))] if ab_rows else []
    summaries = []
    for am in arm_metrics:
        p_txt = f"{am.primary.value} {am.primary.unit}" if am.primary.value is not None else am.primary.status
        s_txt = f"{am.secondary.value}% ({'PASS' if am.meets_limit else 'FAIL'})" if am.secondary.value is not None else am.secondary.status
        summaries.append(f"{am.arm_id}: primary={p_txt}, secondary={s_txt}, n={am.sample_size}")

    return ABTestAnalysis(
        comparison_id=comparison_id,
        arms=arm_metrics,
        varied=varied,
        held_fixed=held_fixed,
        comparable_conditions=comparable,
        statistical_significance=stat_sig,
        p_value_secondary=p_val,
        finding="; ".join(summaries) + f" (significance={stat_sig}).",
        source_ids=list(dict.fromkeys(source_ids)),
        warnings=warnings,
    )
