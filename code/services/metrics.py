"""Marketing metric calculations, interpretation, and time-series trend analysis."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class MetricValue:
    """Structured metric value with status, unit, denominator, and optional CI."""

    name: str
    value: float | int | None
    unit: str
    status: str  # confirmed | pending | unavailable | projected
    definition: str
    numerator: float | int | None = None
    denominator: float | int | None = None
    ci_95_pct: tuple[float, float] | None = None


@dataclass
class PairPerformance:
    """Aggregated performance analysis for one (ad_id, scope_id) pair."""

    ad_id: str
    scope_id: str
    delivery_ids: list[str]
    delivery_dates: list[str]
    impressions: int
    clicks: int
    spend_usd: float
    qualifying_outcomes: int | None
    ctr_pct: MetricValue
    cpc_usd: MetricValue
    cvr_pct: MetricValue
    primary: MetricValue
    secondary: MetricValue
    meets_limit: bool | None
    window_days: int | None
    source_ids: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


@dataclass
class TrendAnalysis:
    """Time-series trend, observation sufficiency, and anomaly summary."""

    direction: str  # improving | declining | stable | insufficient_data
    observation_count: int
    incomplete_reports: int
    anomalies: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def wilson_confidence_interval(
    successes: int, trials: int, z: float = 1.96
) -> tuple[float, float] | None:
    """Compute Wilson score 95% confidence interval (in %) for a binomial proportion."""
    if trials <= 0 or successes < 0 or successes > trials:
        return None
    p = successes / trials
    denom = 1.0 + (z * z) / trials
    center = (p + (z * z) / (2.0 * trials)) / denom
    half = (z * math.sqrt((p * (1.0 - p) + (z * z) / (4.0 * trials)) / trials)) / denom
    low = max(0.0, round(100.0 * (center - half), 2))
    high = min(100.0, round(100.0 * (center + half), 2))
    return (low, high)


def click_through_rate(clicks: int | None, impressions: int | None) -> MetricValue:
    """CTR = 100 * clicks / impressions."""
    defn = "Percentage of ad impressions that resulted in a click."
    if clicks is None or impressions is None:
        return MetricValue("ctr", None, "percent", "pending", defn)
    if impressions <= 0:
        return MetricValue("ctr", None, "percent", "unavailable", defn, clicks, impressions)
    return MetricValue(
        "ctr", round(100.0 * clicks / impressions, 2), "percent", "confirmed", defn, clicks, impressions
    )


def conversion_rate(outcomes: int | None, clicks: int | None) -> MetricValue:
    """Conversion rate = 100 * qualifying_outcomes / clicks."""
    defn = "Percentage of clicks that resulted in a qualifying outcome."
    if outcomes is None or clicks is None:
        return MetricValue("conversion_rate", None, "percent", "pending", defn)
    if clicks <= 0:
        return MetricValue("conversion_rate", None, "percent", "unavailable", defn, outcomes, clicks)
    return MetricValue(
        "conversion_rate", round(100.0 * outcomes / clicks, 2), "percent", "confirmed", defn, outcomes, clicks
    )


def cost_per_click(spend_usd: float | None, clicks: int | None) -> MetricValue:
    """CPC = spend_usd / clicks."""
    defn = "Average media spend in USD per ad click."
    if spend_usd is None or clicks is None:
        return MetricValue("cpc", None, "USD", "pending", defn)
    if clicks <= 0:
        return MetricValue("cpc", None, "USD", "unavailable", defn, spend_usd, clicks)
    return MetricValue("cpc", round(spend_usd / clicks, 2), "USD", "confirmed", defn, spend_usd, clicks)


def cost_per_outcome(
    spend_usd: float | None, outcomes: int | None, name: str = "cost_per_outcome"
) -> MetricValue:
    """Cost per acquisition / qualified outcome / fulfilled order = spend_usd / outcomes."""
    defn = "Media spend in USD divided by confirmed qualifying outcomes."
    if spend_usd is None or outcomes is None:
        return MetricValue(name, None, "USD", "pending", defn)
    if outcomes <= 0:
        return MetricValue(name, None, "USD", "unavailable", defn, spend_usd, outcomes)
    return MetricValue(name, round(spend_usd / outcomes, 2), "USD", "confirmed", defn, spend_usd, outcomes)


def net_value(
    outcomes: int | None,
    spend_usd: float | None,
    outcome_value_usd: float,
    incentive_cost_usd: float = 0.0,
) -> MetricValue:
    """Net value = outcomes * (outcome_value_usd - incentive_cost_usd) - spend_usd."""
    defn = "Total net contribution in USD after per-outcome incentives and media spend."
    if outcomes is None or spend_usd is None:
        return MetricValue("net_value", None, "USD", "pending", defn)
    val = round(outcomes * (outcome_value_usd - incentive_cost_usd) - spend_usd, 2)
    return MetricValue("net_value", val, "USD", "confirmed", defn, outcomes, spend_usd)


def secondary_rate(
    metric_name: str, numerator: int | None, denominator: int | None
) -> MetricValue:
    """Secondary rate = 100 * numerator / denominator with 95% Wilson CI."""
    defn = f"Percentage rate for {metric_name} (100 * numerator / denominator)."
    if numerator is None or denominator is None:
        return MetricValue(metric_name, None, "percent", "pending", defn, numerator, denominator)
    if denominator <= 0:
        return MetricValue(metric_name, None, "percent", "unavailable", defn, numerator, denominator)
    ci = wilson_confidence_interval(numerator, denominator)
    return MetricValue(
        metric_name,
        round(100.0 * numerator / denominator, 2),
        "percent",
        "confirmed",
        defn,
        numerator,
        denominator,
        ci_95_pct=ci,
    )


def interpret_objective_and_guardrail(request: dict[str, Any]) -> dict[str, Any]:
    """Identify primary optimization direction and secondary guardrail semantics."""
    obj = str(request["objective"])
    sec_op = str(request["secondary_operator"])
    direction_map = {
        "cost_per_outcome": ("minimize", "USD"),
        "max_confirmed_outcomes": ("maximize", "count"),
        "net_value": ("maximize", "USD"),
    }
    prim_dir, prim_unit = direction_map.get(obj, ("minimize", "USD"))
    sec_dir = "lower_is_better" if sec_op == "<=" else "higher_is_better"
    return {
        "objective": obj,
        "primary_direction": prim_dir,
        "primary_unit": prim_unit,
        "secondary_metric": str(request["secondary_metric"]),
        "secondary_operator": sec_op,
        "secondary_limit_pct": float(request["secondary_limit_pct"]),
        "secondary_direction": sec_dir,
    }


def analyze_delivery_pair(
    ad_id: str,
    scope_id: str,
    deliveries: list[dict[str, Any]],
    outcomes_map: dict[str, dict[str, Any]],
    secondary_map: dict[str, dict[str, Any]],
    request: dict[str, Any],
    contribution_usd: float | None = None,
    quoted_budget_usd: float | None = None,
    is_indivisible: bool = False,
) -> PairPerformance:
    """Aggregate deliveries for (ad_id, scope_id) into a complete PairPerformance."""
    warnings: list[str] = []
    source_ids: list[str] = [scope_id]

    dids = [str(d["delivery_id"]) for d in deliveries]
    dates = sorted(str(d["delivery_date"]) for d in deliveries)
    source_ids.extend(dids)

    impressions = sum(int(d.get("impressions", 0)) for d in deliveries)
    clicks = sum(int(d.get("clicks", 0)) for d in deliveries)
    spend = float(sum(float(d.get("spend_usd", 0.0)) for d in deliveries))

    ctr = click_through_rate(clicks, impressions)
    cpc = cost_per_click(spend, clicks)

    # Outcome aggregation
    out_rows = [outcomes_map.get(d) for d in dids]
    if any(r is None for r in out_rows):
        outcomes: int | None = None
        out_status = "unavailable"
        warnings.append("Missing outcome report for one or more deliveries.")
    elif any(r["count"] is None or (isinstance(r["count"], float) and math.isnan(r["count"])) for r in out_rows if r):
        outcomes = None
        out_status = "pending"
        warnings.append("Outcome report is still pending settlement.")
    else:
        outcomes = sum(int(r["count"]) for r in out_rows if r)
        out_status = "confirmed"
        source_ids.extend(str(r["report_id"]) for r in out_rows if r)

    cvr = conversion_rate(outcomes, clicks)

    # Secondary aggregation
    sec_metric = str(request["secondary_metric"])
    sec_op = str(request["secondary_operator"])
    sec_lim = float(request["secondary_limit_pct"])
    sec_rows = [secondary_map.get(d) for d in dids]
    window_days: int | None = None

    if any(r is None for r in sec_rows):
        sec_val = MetricValue(sec_metric, None, "percent", "unavailable", "Missing secondary report.")
        meets_limit: bool | None = None
        warnings.append("Missing secondary report for one or more deliveries.")
    elif any(
        r["numerator"] is None
        or r["denominator"] is None
        or (isinstance(r["numerator"], float) and math.isnan(r["numerator"]))
        for r in sec_rows
        if r
    ):
        sec_val = MetricValue(sec_metric, None, "percent", "pending", "Secondary report pending settlement.")
        meets_limit = None
        warnings.append("Secondary report is pending settlement.")
    else:
        num = sum(int(r["numerator"]) for r in sec_rows if r)
        den = sum(int(r["denominator"]) for r in sec_rows if r)
        window_days = max(int(r["window_days"]) for r in sec_rows if r)
        source_ids.extend(str(r["report_id"]) for r in sec_rows if r)
        sec_val = secondary_rate(sec_metric, num, den)
        if sec_val.status == "confirmed" and sec_val.value is not None:
            meets_limit = (sec_val.value <= sec_lim) if sec_op == "<=" else (sec_val.value >= sec_lim)
            if den < 20:
                warnings.append(f"Small secondary sample size (n={den}).")
        else:
            meets_limit = None
            warnings.append("Secondary denominator is zero.")

    # Primary metric
    obj = str(request["objective"])
    val_usd = float(request["outcome_value_usd"]) if request.get("outcome_value_usd") is not None and not (isinstance(request["outcome_value_usd"], float) and math.isnan(request["outcome_value_usd"])) else 0.0
    inc_usd = float(request["incentive_cost_usd"]) if request.get("incentive_cost_usd") is not None and not (isinstance(request["incentive_cost_usd"], float) and math.isnan(request["incentive_cost_usd"])) else 0.0

    if out_status != "confirmed" or outcomes is None:
        unit = "count" if obj == "max_confirmed_outcomes" else "USD"
        primary = MetricValue(obj, None, unit, out_status, f"Primary objective {obj}.")
    elif obj == "cost_per_outcome":
        primary = cost_per_outcome(spend, outcomes, name="cost_per_outcome")
    elif obj == "max_confirmed_outcomes":
        if is_indivisible and quoted_budget_usd and spend > 0:
            proj = int(math.floor(quoted_budget_usd * (outcomes / spend)))
            primary = MetricValue(obj, proj, "count", "projected", "Projected outcomes for indivisible block.")
        else:
            primary = MetricValue(obj, outcomes, "count", "confirmed", "Total confirmed qualifying outcomes.")
    elif obj == "net_value":
        if contribution_usd is not None and quoted_budget_usd and spend > 0:
            proj_out = math.floor(quoted_budget_usd * (outcomes / spend))
            nv = round(proj_out * (contribution_usd - inc_usd) - quoted_budget_usd, 2)
            primary = MetricValue(obj, nv, "USD", "projected", "Projected net value under signed contribution terms.")
        else:
            primary = net_value(outcomes, spend, val_usd, inc_usd)
    else:
        primary = cost_per_outcome(spend, outcomes, name=obj)

    return PairPerformance(
        ad_id=ad_id,
        scope_id=scope_id,
        delivery_ids=dids,
        delivery_dates=dates,
        impressions=impressions,
        clicks=clicks,
        spend_usd=spend,
        qualifying_outcomes=outcomes,
        ctr_pct=ctr,
        cpc_usd=cpc,
        cvr_pct=cvr,
        primary=primary,
        secondary=sec_val,
        meets_limit=meets_limit,
        window_days=window_days,
        source_ids=source_ids,
        warnings=warnings,
    )


def analyze_time_series_trends(
    deliveries: list[dict[str, Any]],
    outcomes_map: dict[str, dict[str, Any]],
    secondary_map: dict[str, dict[str, Any]],
) -> TrendAnalysis:
    """Analyze chronological deliveries for performance trends, incomplete data, and anomalies."""
    ordered = sorted(deliveries, key=lambda d: (str(d["delivery_date"]), str(d["delivery_id"])))
    incomplete = 0
    anomalies: list[str] = []
    notes: list[str] = []
    cpo_points: list[tuple[str, float]] = []

    for d in ordered:
        did = str(d["delivery_id"])
        dt_str = str(d["delivery_date"])
        spend = float(d.get("spend_usd", 0.0))
        out = outcomes_map.get(did)
        sec = secondary_map.get(did)

        if out is None or out.get("count") is None or sec is None or sec.get("numerator") is None:
            incomplete += 1
            continue
        cnt = int(out["count"])
        if spend > 0 and cnt == 0:
            anomalies.append(f"Delivery {did} ({dt_str}) spent ${spend:.2f} with 0 qualifying outcomes.")
        elif cnt > 0:
            cpo_points.append((dt_str, spend / cnt))

    if len(cpo_points) < 2:
        direction = "insufficient_data"
        notes.append("Fewer than 2 settled deliveries available for trend estimation.")
    else:
        first_cpo = cpo_points[0][1]
        last_cpo = cpo_points[-1][1]
        rel_change = (last_cpo - first_cpo) / first_cpo if first_cpo > 0 else 0.0
        if rel_change <= -0.05:
            direction = "improving"
            notes.append(f"Cost per outcome improved from ${first_cpo:.2f} to ${last_cpo:.2f}.")
        elif rel_change >= 0.05:
            direction = "declining"
            notes.append(f"Cost per outcome worsened from ${first_cpo:.2f} to ${last_cpo:.2f}.")
        else:
            direction = "stable"
            notes.append(f"Cost per outcome remained stable (${first_cpo:.2f} to ${last_cpo:.2f}).")

    return TrendAnalysis(
        direction=direction,
        observation_count=len(ordered),
        incomplete_reports=incomplete,
        anomalies=anomalies,
        notes=notes,
    )
