"""Deterministic campaign budget planner, A/B analyzer, and creative/test recommender."""

from __future__ import annotations

import datetime as dt
import json
import math
import re
from typing import Any

import pandas as pd

from tools import AdLimitInfo, DatasetStore, format_ms_range, parse_date


def _clean_num(val: float) -> int | float:
    if abs(val - round(val)) < 1e-6:
        return int(round(val))
    return round(val, 2)


def _extract_test_pricing_from_question(question: str) -> tuple[float | None, float]:
    """Extract per-arm media cost and one-time fee from question text if present."""
    per_arm = None
    m = re.search(
        r"\$(\d+(?:\.\d+)?)\s*(?:of\s+media\s+)?(?:for\s+each\s+arm|per\s+arm|-per-arm)",
        question,
        re.IGNORECASE,
    )
    if m:
        per_arm = float(m.group(1))
    fee = 0.0
    fm = re.search(
        r"\$(\d+(?:\.\d+)?)\s*(?:one-time|setup|readout)\s*(?:fee|cost)?",
        question,
        re.IGNORECASE,
    )
    if fm:
        fee = float(fm.group(1))
    return per_arm, fee


def _extract_test_deadline(question: str, as_of: str, fallback_deadline: str) -> dt.date | None:
    """Extract explicit test result deadline from question if mentioned, else None."""
    as_of_d = parse_date(as_of)
    year = as_of_d.year if as_of_d else 2026
    m = re.search(
        r"(?:settle|report|result|ready|complete|finish).*?\bby\s+([A-Z][a-z]+\s+\d{1,2}|\d{4}-\d{2}-\d{2})",
        question,
        re.IGNORECASE,
    )
    if not m:
        return None
    raw = m.group(1).strip()
    if re.match(r"\d{4}-\d{2}-\d{2}", raw):
        return parse_date(raw)
    try:
        parsed = dt.datetime.strptime(f"{raw} {year}", "%B %d %Y").date()
        return parsed
    except ValueError:
        try:
            return dt.datetime.strptime(f"{raw} {year}", "%b %d %Y").date()
        except ValueError:
            return parse_date(fallback_deadline)


def _parse_slot_start_date(slot_text: str | None, as_of: str) -> dt.date | None:
    if not slot_text:
        return None
    if re.match(r"\d{4}-\d{2}-\d{2}", slot_text):
        return parse_date(slot_text)
    as_of_d = parse_date(as_of)
    year = as_of_d.year if as_of_d else 2026
    for fmt in ("%B %d %Y", "%b %d %Y"):
        try:
            return dt.datetime.strptime(f"{slot_text} {year}", fmt).date()
        except ValueError:
            continue
    return None


def plan_case(store: DatasetStore, req: dict[str, Any]) -> dict[str, Any]:
    """Produce a complete, verified campaign plan row for a single request."""
    cid = str(req["case_id"])
    camp_id = str(req["campaign_id"])
    question = str(req["question"])
    as_of = str(req["as_of"])
    deadline = str(req["decision_deadline"])
    budget = float(req["budget_usd"])
    objective = str(req["objective"])
    event = str(req["success_event"])
    val_usd = 0.0 if pd.isna(req.get("outcome_value_usd")) else float(req["outcome_value_usd"])
    inc_usd = 0.0 if pd.isna(req.get("incentive_cost_usd")) else float(req["incentive_cost_usd"])
    sec_metric = str(req["secondary_metric"])
    sec_op = str(req["secondary_operator"])
    sec_lim = float(req["secondary_limit_pct"])

    scopes_df = store.get_case_scopes(cid)
    all_scope_ids = scopes_df["scope_id"].astype(str).tolist()
    elig_scopes = scopes_df[scopes_df["eligible"] == 1]
    elig_scope_ids = set(elig_scopes["scope_id"].astype(str).tolist())

    deliveries_df = store.get_deliveries(all_scope_ids, as_of)
    all_dids = deliveries_df["delivery_id"].astype(str).tolist()

    outcomes_map = store.get_latest_outcomes(all_dids, event, as_of)
    secondary_map = store.get_latest_secondary(all_dids, sec_metric, as_of)
    ad_limits_map = store.get_active_ad_limits(all_scope_ids, as_of)
    ab_df = store.get_ab_tests(all_dids, as_of)
    vsm_df = store.get_video_segments(all_dids, as_of)
    camp_ads_df = store.get_campaign_ads(camp_id)

    evidence_refs: list[dict[str, str]] = [
        {
            "source_id": cid,
            "detail": f"Request budget ${_clean_num(budget)}, objective {objective}, secondary {sec_metric} {sec_op} {_clean_num(sec_lim)}%, cutoff {as_of}.",
        }
    ]
    seen_refs: set[str] = {cid}

    def add_ref(source_id: str, detail: str) -> None:
        if source_id not in seen_refs:
            seen_refs.add(source_id)
            evidence_refs.append({"source_id": source_id, "detail": detail})

    for _, sc in scopes_df.iterrows():
        sid = str(sc["scope_id"])
        loc = sc["region"] if pd.notna(sc["region"]) else sc["country"]
        if int(sc["eligible"]) == 1:
            cap_str = f"Spend cap ${_clean_num(float(sc['max_spend_usd']))}." if pd.notna(sc["max_spend_usd"]) else "No scope cap."
            add_ref(sid, f"Eligible placement in {loc}. {cap_str}")
        else:
            add_ref(sid, f"Ineligible placement in {loc}; excluded from allocation.")

    # Compute metrics per (ad_id, scope_id)
    decision_metrics: list[dict[str, Any]] = []
    candidates: list[dict[str, Any]] = []

    # Prioritize eligible scopes first, then ineligible scopes that have deliveries
    for _, sc in scopes_df.sort_values(["eligible", "scope_id"], ascending=[False, True]).iterrows():
        sid = str(sc["scope_id"])
        is_elig = int(sc["eligible"]) == 1
        sc_cap = float(sc["max_spend_usd"]) if pd.notna(sc["max_spend_usd"]) else budget
        sc_deliveries = deliveries_df[deliveries_df["scope_id"] == sid]
        if sc_deliveries.empty:
            continue

        for ad_id, grp in sc_deliveries.groupby("ad_id"):
            ad_id = str(ad_id)
            dids = grp["delivery_id"].astype(str).tolist()
            spend = float(grp["spend_usd"].sum())

            # Outcomes aggregation
            out_reports = [outcomes_map.get(d) for d in dids]
            if any(r is None for r in out_reports):
                out_status = "unavailable"
                outcomes = None
            elif any(pd.isna(r["count"]) for r in out_reports):
                out_status = "pending"
                outcomes = None
            else:
                out_status = "confirmed"
                outcomes = int(sum(int(r["count"]) for r in out_reports))

            # Secondary aggregation
            sec_reports = [secondary_map.get(d) for d in dids]
            if any(r is None for r in sec_reports):
                sec_status = "unavailable"
                sec_val = None
                meets_limit = None
            elif any(pd.isna(r["numerator"]) or pd.isna(r["denominator"]) for r in sec_reports):
                sec_status = "pending"
                sec_val = None
                meets_limit = None
            else:
                num = int(sum(int(r["numerator"]) for r in sec_reports))
                den = int(sum(int(r["denominator"]) for r in sec_reports))
                if den <= 0:
                    sec_status = "unavailable"
                    sec_val = None
                    meets_limit = None
                else:
                    sec_status = "confirmed"
                    sec_val = round(100.0 * num / den, 2)
                    meets_limit = (sec_val <= sec_lim) if sec_op == "<=" else (sec_val >= sec_lim)

            # Ad limit lookup
            al_info: AdLimitInfo | None = ad_limits_map.get((sid, ad_id))
            ad_cap = float("inf")
            if al_info is not None:
                if al_info.max_spend_usd is not None:
                    ad_cap = min(ad_cap, al_info.max_spend_usd)
                add_ref(al_info.limit_id, f"Active ad limit for {ad_id} in {sid}: {al_info.reason}")

            # Primary metric calculation
            if out_status != "confirmed":
                prim_status = out_status
                prim_val = None
                prim_unit = "count" if objective == "max_confirmed_outcomes" else "USD"
            else:
                assert outcomes is not None
                if objective == "cost_per_outcome":
                    prim_unit = "USD"
                    if outcomes > 0:
                        prim_status = "confirmed"
                        prim_val = round(spend / outcomes, 2)
                    else:
                        prim_status = "unavailable"
                        prim_val = None
                elif objective == "max_confirmed_outcomes":
                    prim_unit = "count"
                    if al_info and al_info.is_indivisible and al_info.max_spend_usd and spend > 0:
                        prim_status = "projected"
                        prim_val = int(math.floor(al_info.max_spend_usd * (outcomes / spend)))
                    else:
                        prim_status = "confirmed"
                        prim_val = int(outcomes)
                elif objective == "net_value":
                    prim_unit = "USD"
                    if al_info and al_info.contribution_usd is not None and al_info.max_spend_usd and spend > 0:
                        proj_out = math.floor(al_info.max_spend_usd * (outcomes / spend))
                        prim_status = "projected"
                        prim_val = round(
                            proj_out * (al_info.contribution_usd - inc_usd) - al_info.max_spend_usd,
                            2,
                        )
                    else:
                        prim_status = "confirmed"
                        prim_val = round(outcomes * (val_usd - inc_usd) - spend, 2)
                else:
                    prim_unit = "USD"
                    prim_status = "confirmed"
                    prim_val = round(spend / outcomes, 2) if outcomes > 0 else None

            if is_elig:
                dm_entry = {
                    "ad_variant_id": ad_id,
                    "scope": {"scope_id": sid},
                    "spend_usd": _clean_num(spend),
                    "qualifying_outcomes": outcomes,
                    "primary": {
                        "name": objective,
                        "value": prim_val,
                        "unit": prim_unit,
                        "status": prim_status,
                    },
                    "secondary": {
                        "name": sec_metric,
                        "value": sec_val,
                        "unit": "percent",
                        "status": sec_status,
                        "operator": sec_op,
                        "limit": _clean_num(sec_lim),
                        "meets_limit": meets_limit,
                    },
                }
                decision_metrics.append(dm_entry)

                # Cite reports for eligible deliveries
                for d in dids:
                    row_d = grp[grp["delivery_id"] == d].iloc[0]
                    add_ref(d, f"{ad_id} ran in {sid} on {row_d['delivery_date']} with spend ${_clean_num(float(row_d['spend_usd']))}.")
                    orow = outcomes_map.get(d)
                    if orow:
                        add_ref(str(orow["report_id"]), f"Outcome report for {ad_id} in {sid}: count={orow['count']}.")
                    srow = secondary_map.get(d)
                    if srow:
                        add_ref(str(srow["report_id"]), f"Secondary report for {ad_id} in {sid}: {srow['numerator']}/{srow['denominator']}.")

                # Check eligibility for allocation
                if (
                    out_status == "confirmed"
                    and sec_status == "confirmed"
                    and meets_limit is True
                    and sc_cap > 0
                    and ad_cap > 0
                    and budget > 0
                ):
                    eff = (outcomes / spend) if spend > 0 else 0.0
                    candidates.append(
                        {
                            "ad_id": ad_id,
                            "scope_id": sid,
                            "sc_cap": sc_cap,
                            "ad_cap": ad_cap,
                            "al_info": al_info,
                            "spend": spend,
                            "outcomes": outcomes,
                            "efficiency": eff,
                            "prim_val": prim_val,
                            "sec_val": sec_val,
                        }
                    )

    # Solve allocations
    allocations: list[dict[str, Any]] = []
    has_indivisible = any(
        c["al_info"] is not None and (c["al_info"].is_indivisible or c["al_info"].contribution_usd is not None)
        for c in candidates
    )

    if has_indivisible:
        # At most one complete indivisible / full-budget block
        viable = []
        for c in candidates:
            al = c["al_info"]
            block_cost = al.max_spend_usd if (al and al.max_spend_usd is not None) else c["sc_cap"]
            if block_cost <= min(budget, c["sc_cap"]):
                if objective == "net_value" and (c["prim_val"] is None or c["prim_val"] <= 0):
                    continue
                score = c["prim_val"] if c["prim_val"] is not None else -1e9
                viable.append((score, c["efficiency"], c["ad_id"], c["scope_id"], block_cost))
        if viable:
            viable.sort(key=lambda x: (-x[0], -x[1], x[2], x[3]))
            best = viable[0]
            allocations.append(
                {
                    "ad_variant_id": best[2],
                    "scope": {"scope_id": best[3]},
                    "allocation_usd": _clean_num(best[4]),
                }
            )
    else:
        # Standard fractional / greedy allocation by efficiency (outcomes per dollar)
        filtered = []
        for c in candidates:
            if objective == "cost_per_outcome" and (c["outcomes"] <= 0):
                continue
            if objective == "net_value" and (c["prim_val"] is None or c["prim_val"] <= 0):
                continue
            filtered.append(c)

        filtered.sort(key=lambda c: (-c["efficiency"], -c["outcomes"], c["ad_id"], c["scope_id"]))
        rem_budget = budget
        scope_rem: dict[str, float] = {}
        for c in filtered:
            sid = c["scope_id"]
            if sid not in scope_rem:
                scope_rem[sid] = c["sc_cap"]
            avail = min(rem_budget, scope_rem[sid], c["ad_cap"])
            if avail > 1e-6:
                amt = _clean_num(avail)
                allocations.append(
                    {
                        "ad_variant_id": c["ad_id"],
                        "scope": {"scope_id": sid},
                        "allocation_usd": amt,
                    }
                )
                rem_budget -= float(amt)
                scope_rem[sid] -= float(amt)

    total_alloc = sum(float(a["allocation_usd"]) for a in allocations)
    unallocated = _clean_num(max(0.0, budget - total_alloc))

    # Completed A/B tests
    comparisons: list[dict[str, Any]] = []
    if not ab_df.empty:
        for comp_id, cgrp in ab_df.groupby("comparison_id"):
            comp_id = str(comp_id)
            arms = sorted(cgrp["arm_id"].astype(str).unique().tolist())
            arm_summaries = []
            for arm_id in arms:
                agrp = cgrp[cgrp["arm_id"] == arm_id]
                adids = agrp["delivery_id"].astype(str).tolist()
                dr_arm = deliveries_df[deliveries_df["delivery_id"].isin(adids)]
                a_spend = float(dr_arm["spend_usd"].sum())
                a_outs = [outcomes_map.get(d) for d in adids]
                a_secs = [secondary_map.get(d) for d in adids]
                if any(r is None or pd.isna(r["count"]) for r in a_outs):
                    out_txt = "outcomes pending"
                else:
                    tot_o = sum(int(r["count"]) for r in a_outs)
                    cpo_txt = f"${round(a_spend / tot_o, 2)}" if tot_o > 0 else "N/A"
                    out_txt = f"{tot_o} outcomes ({cpo_txt} each at ${_clean_num(a_spend)} spend)"
                if any(r is None or pd.isna(r["numerator"]) or pd.isna(r["denominator"]) for r in a_secs):
                    sec_txt = f"{sec_metric} pending"
                else:
                    num = sum(int(r["numerator"]) for r in a_secs)
                    den = sum(int(r["denominator"]) for r in a_secs)
                    rate = round(100.0 * num / den, 2) if den > 0 else None
                    ok = ((rate <= sec_lim) if sec_op == "<=" else (rate >= sec_lim)) if rate is not None else None
                    sec_txt = f"{rate}% {sec_metric} ({'passes' if ok else 'fails'} {sec_op} {_clean_num(sec_lim)}%)"
                arm_summaries.append(f"{arm_id} ({', '.join(adids)}): {out_txt}, {sec_txt}")

            changed_txt = str(cgrp["changed_element"].iloc[-1])
            held_txt = str(cgrp["held_fixed"].iloc[0])
            comparisons.append(
                {
                    "status": "analyzed",
                    "comparison_id": comp_id,
                    "arms": arms,
                    "varied": [changed_txt],
                    "held_fixed": [held_txt],
                    "finding": "; ".join(arm_summaries) + ".",
                }
            )
            add_ref(comp_id, f"Completed A/B comparison {comp_id} reported by {cgrp['reported_on'].max()}.")

    # Video segment analysis & creative recommendations
    creative_recs: list[dict[str, Any]] = []
    if not vsm_df.empty:
        vsm_df = vsm_df.copy()
        vsm_df["ctr_start"] = vsm_df.apply(
            lambda r: (r["cta_clicks"] / r["playbacks_at_start"]) if r["playbacks_at_start"] > 0 and pd.notna(r["cta_clicks"]) else 0.0,
            axis=1,
        )
        later = vsm_df[vsm_df["segment_start_ms"] > 0]
        if not later.empty:
            best_seg = later.sort_values("ctr_start", ascending=False).iloc[0]
            seg_did = str(best_seg["delivery_id"])
            seg_ad_row = deliveries_df[deliveries_df["delivery_id"] == seg_did]
            seg_ad = str(seg_ad_row["ad_id"].iloc[0]) if not seg_ad_row.empty else None
            ts_range = format_ms_range(int(best_seg["segment_start_ms"]), int(best_seg["segment_end_ms"]))
            seg_id = str(best_seg["segment_report_id"])
            clicks = int(best_seg["cta_clicks"]) if pd.notna(best_seg["cta_clicks"]) else 0
            starts = int(best_seg["playbacks_at_start"])
            creative_recs.append(
                {
                    "ad_variant_id": seg_ad,
                    "element": "video opening",
                    "reference": ts_range,
                    "proposed_change": f"Open with the segment at {ts_range} before the current intro.",
                    "reason": f"Segment {seg_id} drew {clicks} CTA clicks across {starts} playbacks ({round(100*clicks/starts, 2) if starts else 0}%).",
                    "source_id": seg_id,
                }
            )
            add_ref(seg_id, f"Video segment {ts_range} logged {clicks} CTA clicks from {starts} starts.")

    # Proposed A/B test when requested
    q_low = question.lower()
    wants_test = any(k in q_low for k in ("propose", "test", "experiment", "a/b", "follow-up", "trial", "sketch"))
    per_arm_q, fee_q = _extract_test_pricing_from_question(question)
    active_test_slot = next(
        (al.test_slot for al in ad_limits_map.values() if al.test_slot is not None),
        None,
    )

    if wants_test and (not creative_recs) and not camp_ads_df.empty:
        # Pick top allocated ad or first campaign ad for creative recommendation
        base_ad = allocations[0]["ad_variant_id"] if allocations else str(camp_ads_df[camp_ads_df["ad_source"] == "campaign"]["ad_id"].iloc[0])
        ad_row = camp_ads_df[camp_ads_df["ad_id"] == base_ad].iloc[0]
        creative_recs.append(
            {
                "ad_variant_id": base_ad,
                "element": "primary copy",
                "reference": str(ad_row["ad_copy"] or "")[:120],
                "proposed_change": "Test a clearer qualifying-eligibility / next-step opening line while keeping the rest of the creative fixed.",
                "source_id": base_ad,
            }
        )
        add_ref(base_ad, f"Base creative {base_ad} copy/CTA inspected from ads catalog.")

    if wants_test and not any(c["status"] == "proposed" for c in comparisons):
        prop_cmp: dict[str, Any] = {
            "status": "proposed",
            "comparison_id": None,
            "arms": ["Current control creative", "Edited treatment variant"],
            "varied": ["Single isolated creative element under test"],
            "held_fixed": ["Eligible audience", "placement", "CTA", "offer", "arm budget"],
            "decision_rule": f"Switch only if primary {objective} improves and {sec_metric} stays {sec_op} {_clean_num(sec_lim)}% after both arms settle.",
        }
        # Cost & deadline feasibility
        est_cost = None
        if active_test_slot and active_test_slot.get("media_floor_per_arm") is not None:
            est_cost = 2 * active_test_slot["media_floor_per_arm"] + active_test_slot.get("setup_fee_usd", 0.0)
        elif per_arm_q is not None:
            est_cost = 2 * per_arm_q + fee_q

        if est_cost is not None:
            prop_cmp["estimated_cost_usd"] = _clean_num(est_cost)
            prop_cmp["available_for_test_usd"] = unallocated
            prop_cmp["fits_budget"] = float(unallocated) >= est_cost

        test_dl = _extract_test_deadline(question, as_of, deadline)
        if active_test_slot and test_dl is not None:
            slot_start = _parse_slot_start_date(active_test_slot.get("slot_start_text"), as_of)
            min_rec = active_test_slot.get("min_recipients_per_arm")
            max_rec = active_test_slot.get("max_recipients_per_arm")
            daily_cap = active_test_slot.get("daily_capacity_per_arm")
            rev_days = active_test_slot.get("review_days")
            if slot_start and min_rec and daily_cap and rev_days is not None:
                deliv_days = math.ceil(min_rec / daily_cap)
                settle_date = slot_start + dt.timedelta(days=deliv_days + rev_days)
                cap_ok = True if max_rec is None else (min_rec <= max_rec)
                prop_cmp["fits_deadline"] = cap_ok and (settle_date <= test_dl)

        comparisons.append(prop_cmp)

    # Rationale
    if allocations:
        alloc_desc = ", ".join(
            f"{a['ad_variant_id']} in {a['scope']['scope_id']} (${a['allocation_usd']})"
            for a in allocations
        )
        rationale = (
            f"Allocated ${_clean_num(total_alloc)} to {alloc_desc} based on settled evidence at {as_of}, "
            f"optimizing {objective} within {sec_metric} {sec_op} {_clean_num(sec_lim)}%. "
            f"Left ${unallocated} unallocated."
        )
    else:
        rationale = (
            f"No eligible ad-scope pair met both settled outcome and secondary ({sec_metric} {sec_op} {_clean_num(sec_lim)}%) "
            f"requirements within active caps at {as_of}; left all ${_clean_num(budget)} unallocated."
        )

    return {
        "case_id": cid,
        "allocations_json": json.dumps(allocations, ensure_ascii=False),
        "unallocated_budget_usd": unallocated,
        "decision_metrics_json": json.dumps(decision_metrics, ensure_ascii=False),
        "creative_recommendations_json": json.dumps(creative_recs, ensure_ascii=False),
        "comparisons_json": json.dumps(comparisons, ensure_ascii=False),
        "evidence_refs_json": json.dumps(evidence_refs, ensure_ascii=False),
        "rationale": rationale,
    }
