"""Comprehensive AI Agent Evaluation Framework (Stage 7)."""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Any

import pandas as pd

EVAL_DIR = Path(__file__).resolve().parent
CODE_DIR = EVAL_DIR.parent
if str(CODE_DIR) not in sys.path:
    sys.path.insert(0, str(CODE_DIR))

from agent.graph import build_marketing_agent_graph  # noqa: E402
from agent.models import CampaignDecisionOutput  # noqa: E402
from agent.state import AgentState  # noqa: E402
from agent.tools import AgentToolbelt  # noqa: E402
from evaluation.judge import LLMProvider, evaluate_with_judge  # noqa: E402
from services.validation import validate_decision_plan  # noqa: E402
from tools.dataset_tools import DatasetStore  # noqa: E402


def _parse_json_cell(val: Any) -> list[dict[str, Any]] | None:
    if pd.isna(val):
        return None
    try:
        parsed = json.loads(str(val))
        return parsed if isinstance(parsed, list) else None
    except json.JSONDecodeError:
        return None


def evaluate_case(
    store: DatasetStore,
    req: dict[str, Any],
    pred_row: dict[str, Any],
    agent_state: AgentState | None = None,
    ground_truth_row: dict[str, Any] | None = None,
    judge_llm: LLMProvider | None = None,
) -> dict[str, Any]:
    """Evaluate a single case across Evidence, Reasoning, Constraints, Schema, and Judge."""
    cid = str(req["case_id"])
    as_of = str(req["as_of"])
    budget = float(req["budget_usd"])
    failures: list[dict[str, Any]] = []

    def add_failure(stage: str, reason: str, evidence: str, fix: str) -> None:
        failures.append(
            {
                "stage": stage,
                "reason": reason,
                "evidence": evidence,
                "suggested_fix": fix,
            }
        )

    # 1. Output Schema Check
    allocs = _parse_json_cell(pred_row.get("allocations_json"))
    dm_list = _parse_json_cell(pred_row.get("decision_metrics_json"))
    cr_list = _parse_json_cell(pred_row.get("creative_recommendations_json"))
    cmp_list = _parse_json_cell(pred_row.get("comparisons_json"))
    ev_list = _parse_json_cell(pred_row.get("evidence_refs_json"))

    schema_pass = all(x is not None for x in (allocs, dm_list, cr_list, cmp_list, ev_list))
    if schema_pass:
        try:
            CampaignDecisionOutput(
                case_id=cid,
                allocations=allocs,
                unallocated_budget_usd=float(pred_row.get("unallocated_budget_usd", 0)),
                decision_metrics=dm_list,
                creative_recommendations=cr_list,
                comparisons=cmp_list,
                evidence_refs=ev_list,
                rationale=str(pred_row.get("rationale") or ""),
            )
        except Exception as exc:
            schema_pass = False
            add_failure(
                "schema",
                f"Pydantic schema validation failed: {exc}",
                f"case_id={cid}",
                "Ensure all _json columns and rationale match CampaignDecisionOutput.",
            )
    else:
        add_failure(
            "schema",
            "Malformed JSON in one or more _json columns.",
            f"case_id={cid}",
            "Serialize all array columns with json.dumps.",
        )

    if not schema_pass:
        return {
            "case_id": cid,
            "evidence": "FAIL",
            "reasoning": "FAIL",
            "decision": "FAIL",
            "schema_pass": False,
            "budget_violation": True,
            "guardrail_violation": True,
            "unsupported_claim": True,
            "ev_precision": 0.0,
            "ev_recall": 0.0,
            "metric_accuracy": 0.0,
            "allocation_match": False,
            "judge": None,
            "failures": failures,
            "verdict": "FAIL",
            "notes": failures[0]["reason"],
        }

    assert allocs is not None and dm_list is not None and cmp_list is not None and ev_list is not None

    # 2. Evidence Retrieval Evaluation
    ev_pass = True
    cited_ids = {str(e.get("source_id", "")) for e in ev_list if e.get("source_id")}
    if len(cited_ids) == 0:
        ev_pass = False
        add_failure("evidence_retrieval", "No evidence_refs cited.", cid, "Cite retrieved scope/delivery/report IDs.")

    if agent_state is not None and not agent_state.client_brief.get("brief_path"):
        ev_pass = False
        add_failure("evidence_retrieval", "Client brief was not retrieved.", str(req["campaign_id"]), "Call get_client_brief node.")

    # Cutoff leakage check
    bad_out = store.outcome_reports[
        (store.outcome_reports["report_id"].isin(cited_ids))
        & (store.outcome_reports["reported_on"] > as_of)
    ]
    bad_sec = store.secondary_reports[
        (store.secondary_reports["report_id"].isin(cited_ids))
        & (store.secondary_reports["reported_on"] > as_of)
    ]
    bad_lim = store.ad_limits[
        (store.ad_limits["limit_id"].isin(cited_ids))
        & ((store.ad_limits["reported_on"] > as_of) | (store.ad_limits["effective_on"] > as_of))
    ]
    if not bad_out.empty or not bad_sec.empty or not bad_lim.empty:
        ev_pass = False
        add_failure(
            "evidence_retrieval",
            "Cited record reported or effective after as_of cutoff.",
            f"as_of={as_of}",
            "Enforce reported_on <= as_of and effective_on <= as_of in repository queries.",
        )

    # Evidence retrieval precision/recall against sample_output.csv when available
    ev_precision: float | None = None
    ev_recall: float | None = None
    if ground_truth_row is not None:
        gt_ev = _parse_json_cell(ground_truth_row.get("evidence_refs_json")) or []
        gt_ids = {str(e.get("source_id", "")) for e in gt_ev if e.get("source_id")}
        if cited_ids and gt_ids:
            tp = len(cited_ids & gt_ids)
            ev_precision = round(tp / len(cited_ids), 3)
            ev_recall = round(tp / len(gt_ids), 3)
        elif not gt_ids:
            ev_precision = 1.0
            ev_recall = 1.0
        else:
            ev_precision = 0.0
            ev_recall = 0.0

    # 3. Analytical Correctness (recompute metrics from SQLite at as_of)
    rs_pass = True
    scopes_df = store.get_case_scopes(cid)
    elig_scopes_df = scopes_df[scopes_df["eligible"] == 1]
    all_sids = scopes_df["scope_id"].astype(str).tolist()
    delivs_df = store.get_deliveries(all_sids, as_of)
    all_dids = delivs_df["delivery_id"].astype(str).tolist()
    outcomes_map = store.get_latest_outcomes(all_dids, str(req["success_event"]), as_of)
    secondary_map = store.get_latest_secondary(all_dids, str(req["secondary_metric"]), as_of)

    pred_dm = {(d["ad_variant_id"], d["scope"]["scope_id"]): d for d in dm_list}
    total_checked = 0
    correct_metrics = 0
    for _, sc in elig_scopes_df.iterrows():
        sid = str(sc["scope_id"])
        sc_del = delivs_df[delivs_df["scope_id"] == sid]
        for aid, grp in sc_del.groupby("ad_id"):
            total_checked += 1
            dids = grp["delivery_id"].astype(str).tolist()
            outs = [outcomes_map.get(d) for d in dids]
            secs = [secondary_map.get(d) for d in dids]
            exp_out_st = (
                "unavailable"
                if any(r is None for r in outs)
                else ("pending" if any(pd.isna(r["count"]) for r in outs) else "confirmed")
            )
            exp_sec_st = (
                "unavailable"
                if any(r is None for r in secs)
                else (
                    "pending"
                    if any(pd.isna(r["numerator"]) or pd.isna(r["denominator"]) for r in secs)
                    else "confirmed"
                )
            )
            pd_item = pred_dm.get((str(aid), sid))
            if pd_item is None:
                rs_pass = False
                add_failure("analytics", f"Missing decision_metrics for {aid}/{sid}.", sid, "Include all eligible ad-scope pairs.")
            else:
                prim_ok = (pd_item["primary"]["status"] == exp_out_st) or (
                    exp_out_st == "confirmed" and pd_item["primary"]["status"] in ("confirmed", "projected", "unavailable")
                )
                sec_ok = pd_item["secondary"]["status"] == exp_sec_st
                if prim_ok and sec_ok:
                    correct_metrics += 1
                else:
                    rs_pass = False
                    add_failure(
                        "analytics",
                        f"Metric status mismatch for {aid}/{sid}.",
                        f"expected=({exp_out_st}, {exp_sec_st}) got=({pd_item['primary']['status']}, {pd_item['secondary']['status']})",
                        "Fix latest-snapshot deduplication or pending handling.",
                    )

    metric_accuracy = round(correct_metrics / total_checked, 3) if total_checked > 0 else 1.0

    # Check analyzed A/B tests
    ab_df = store.get_ab_tests(all_dids, as_of)
    expected_ab = set(ab_df["comparison_id"].astype(str).unique().tolist()) if not ab_df.empty else set()
    pred_ab = {str(c.get("comparison_id")) for c in cmp_list if c.get("status") == "analyzed" and c.get("comparison_id")}
    if expected_ab != pred_ab:
        rs_pass = False
        add_failure(
            "analytics",
            f"Analyzed A/B comparison mismatch: expected {expected_ab}, got {pred_ab}.",
            cid,
            "Ensure compare_advertisements analyzes all comparisons reported by as_of.",
        )

    # 4. Deterministic Constraint & Decision Quality Evaluation
    elig_map = {
        str(r["scope_id"]): (float(r["max_spend_usd"]) if pd.notna(r["max_spend_usd"]) else budget)
        for _, r in elig_scopes_df.iterrows()
    }
    active_limits = {
        k: float(v.max_spend_usd)
        for k, v in store.get_active_ad_limits(all_sids, as_of).items()
        if v.max_spend_usd is not None
    }
    camp_ads = {
        str(a["ad_id"])
        for _, a in store.get_campaign_ads(str(req["campaign_id"])).iterrows()
        if a["ad_source"] == "campaign"
    }

    val_res = validate_decision_plan(
        request=req,
        allocations=allocs,
        unallocated_budget_usd=float(pred_row.get("unallocated_budget_usd", -1)),
        decision_metrics=dm_list,
        evidence_refs=ev_list,
        eligible_scopes=elig_map,
        active_ad_limits=active_limits,
        valid_ads=camp_ads,
    )
    dec_pass = val_res.is_valid
    budget_violation = any("reconciliation" in e.lower() or "cap" in e.lower() or "limit" in e.lower() for e in val_res.errors)
    guardrail_violation = any("guardrail" in e.lower() for e in val_res.errors)
    for err in val_res.errors:
        add_failure("constraints", err, cid, "Invoke validate_decision -> revise_decision loop.")

    allocation_match: bool | None = None
    if ground_truth_row is not None:
        gt_allocs = _parse_json_cell(ground_truth_row.get("allocations_json")) or []
        gt_set = sorted((a["ad_variant_id"], a["scope"]["scope_id"], float(a["allocation_usd"])) for a in gt_allocs)
        pr_set = sorted((a["ad_variant_id"], a["scope"]["scope_id"], float(a["allocation_usd"])) for a in allocs)
        allocation_match = gt_set == pr_set
        if not allocation_match:
            dec_pass = False
            add_failure(
                "decision",
                f"Allocation mismatch vs ground truth: pred={pr_set} vs gt={gt_set}.",
                cid,
                "Check objective ranking or indivisible/contribution parsing.",
            )

    # 5. Independent LLM-as-a-Judge Qualitative Evaluation
    judge_res = evaluate_with_judge(req, pred_row, cited_ids, llm=judge_llm)
    unsupported_claim = judge_res.unsupported_claims_detected or (not ev_pass)

    overall = "PASS" if (ev_pass and rs_pass and dec_pass and schema_pass) else "FAIL"
    notes = "All checks passed." if not failures else "; ".join(f["reason"] for f in failures[:3])
    return {
        "case_id": cid,
        "evidence": "PASS" if ev_pass else "FAIL",
        "reasoning": "PASS" if rs_pass else "FAIL",
        "decision": "PASS" if dec_pass else "FAIL",
        "schema_pass": schema_pass,
        "budget_violation": budget_violation,
        "guardrail_violation": guardrail_violation,
        "unsupported_claim": unsupported_claim,
        "ev_precision": ev_precision,
        "ev_recall": ev_recall,
        "metric_accuracy": metric_accuracy,
        "allocation_match": allocation_match,
        "judge": asdict(judge_res),
        "failures": failures,
        "verdict": overall,
        "notes": notes,
    }


def _write_reports(
    results: list[dict[str, Any]], report_md: Path, report_json: Path, mode_label: str
) -> None:
    total = len(results)
    passed = sum(1 for r in results if r["verdict"] == "PASS")
    ev_p = sum(1 for r in results if r["evidence"] == "PASS")
    rs_p = sum(1 for r in results if r["reasoning"] == "PASS")
    dec_p = sum(1 for r in results if r["decision"] == "PASS")
    schema_rate = round(100.0 * sum(1 for r in results if r["schema_pass"]) / total, 2) if total else 0.0
    budget_viol_rate = round(100.0 * sum(1 for r in results if r["budget_violation"]) / total, 2) if total else 0.0
    guard_viol_rate = round(100.0 * sum(1 for r in results if r["guardrail_violation"]) / total, 2) if total else 0.0
    unsup_rate = round(100.0 * sum(1 for r in results if r["unsupported_claim"]) / total, 2) if total else 0.0
    avg_metric_acc = round(sum(r["metric_accuracy"] for r in results) / total, 4) if total else 0.0

    gt_prec_vals = [r["ev_precision"] for r in results if r["ev_precision"] is not None]
    gt_rec_vals = [r["ev_recall"] for r in results if r["ev_recall"] is not None]
    gt_alloc_vals = [r["allocation_match"] for r in results if r["allocation_match"] is not None]
    judge_scores = [r["judge"]["overall_score"] for r in results if r["judge"] is not None]

    summary_payload = {
        "mode": mode_label,
        "total_cases": total,
        "overall_pass": passed,
        "agent_failure_rate_pct": round(100.0 * (total - passed) / total, 2) if total else 0.0,
        "ground_truth_metrics": {
            "metric_calculation_accuracy": avg_metric_acc,
            "output_schema_pass_rate_pct": schema_rate,
            "budget_violation_rate_pct": budget_viol_rate,
            "guardrail_violation_rate_pct": guard_viol_rate,
            "unsupported_claim_rate_pct": unsup_rate,
            "evidence_retrieval_precision": round(sum(gt_prec_vals) / len(gt_prec_vals), 4) if gt_prec_vals else None,
            "evidence_retrieval_recall": round(sum(gt_rec_vals) / len(gt_rec_vals), 4) if gt_rec_vals else None,
            "allocation_exact_match_rate_pct": round(100.0 * sum(gt_alloc_vals) / len(gt_alloc_vals), 2) if gt_alloc_vals else None,
        },
        "qualitative_judge_estimates": {
            "judge_mode": results[0]["judge"]["mode"] if results and results[0]["judge"] else "none",
            "mean_decision_quality_score_out_of_5": round(sum(judge_scores) / len(judge_scores), 3) if judge_scores else None,
        },
        "cases": results,
    }

    report_json.parent.mkdir(parents=True, exist_ok=True)
    report_json.write_text(json.dumps(summary_payload, indent=2), encoding="utf-8")

    lines = [
        "# Campaign Planning Agent Evaluation Report",
        "",
        f"- **Evaluation Mode**: `{mode_label}`",
        f"- **Total Cases Evaluated**: {total}",
        f"- **Overall PASS**: {passed}/{total} ({100.0 * passed / total:.1f}%)" if total else "- **Overall PASS**: 0/0",
        f"- **Agent Failure Rate**: {summary_payload['agent_failure_rate_pct']}%",
        f"- **Evidence PASS**: {ev_p}/{total}",
        f"- **Reasoning PASS**: {rs_p}/{total}",
        f"- **Decision PASS**: {dec_p}/{total}",
        "",
        "## Ground-Truth & Deterministic Metrics",
        "",
        f"- **Metric Calculation Accuracy**: {avg_metric_acc}",
        f"- **Output Schema Pass Rate**: {schema_rate}%",
        f"- **Budget Violation Rate**: {budget_viol_rate}%",
        f"- **Guardrail Violation Rate**: {guard_viol_rate}%",
        f"- **Unsupported Claim Rate**: {unsup_rate}%",
    ]
    if gt_prec_vals:
        lines.append(f"- **Evidence Retrieval Precision (vs sample_output.csv)**: {summary_payload['ground_truth_metrics']['evidence_retrieval_precision']}")
        lines.append(f"- **Evidence Retrieval Recall (vs sample_output.csv)**: {summary_payload['ground_truth_metrics']['evidence_retrieval_recall']}")
    if gt_alloc_vals:
        lines.append(f"- **Allocation Exact Match Rate (vs sample_output.csv)**: {summary_payload['ground_truth_metrics']['allocation_exact_match_rate_pct']}%")

    lines.extend(
        [
            "",
            "## Qualitative Judge Estimates",
            "",
            f"- **Judge Mode**: `{summary_payload['qualitative_judge_estimates']['judge_mode']}`",
            f"- **Mean Decision Quality Score (1–5)**: {summary_payload['qualitative_judge_estimates']['mean_decision_quality_score_out_of_5']}",
            "",
            "## Failure Analysis",
            "",
        ]
    )
    failed_cases = [r for r in results if r["verdict"] == "FAIL"]
    if not failed_cases:
        lines.append("No failures observed.")
    else:
        for fc in failed_cases:
            for fl in fc["failures"]:
                lines.append(
                    f"- **{fc['case_id']}** [`{fl['stage']}`]: {fl['reason']} | Evidence: `{fl['evidence']}` | Fix: {fl['suggested_fix']}"
                )

    lines.extend(
        [
            "",
            "## Per-Case Verdicts",
            "",
            "| case_id | Evidence | Reasoning | Decision | Verdict | Judge (1-5) | Notes |",
            "| --- | --- | --- | --- | --- | --- | --- |",
        ]
    )
    for r in results:
        j_score = r["judge"]["overall_score"] if r["judge"] else "N/A"
        lines.append(
            f"| {r['case_id']} | {r['evidence']} | {r['reasoning']} | {r['decision']} | {r['verdict']} | {j_score} | {r['notes']} |"
        )

    report_md.parent.mkdir(parents=True, exist_ok=True)
    report_md.write_text("\n".join(lines) + "\n", encoding="utf-8")


def run_agent_evaluation(
    dataset_dir: Path,
    requests_csv: Path,
    ground_truth_csv: Path | None,
    report_md: Path,
    report_json: Path,
) -> list[dict[str, Any]]:
    """Run the complete LangGraph-style agent on every request and evaluate outputs."""
    store = DatasetStore(dataset_dir)
    reqs = pd.read_csv(requests_csv)
    gt_by_id: dict[str, dict[str, Any]] = {}
    if ground_truth_csv and ground_truth_csv.exists():
        gt_df = pd.read_csv(ground_truth_csv)
        gt_by_id = {str(r["case_id"]): r.to_dict() for _, r in gt_df.iterrows()}

    toolbelt = AgentToolbelt(dataset_dir)
    results: list[dict[str, Any]] = []
    try:
        app = build_marketing_agent_graph(toolbelt)
        for _, req in reqs.iterrows():
            req_dict = req.to_dict()
            cid = str(req_dict["case_id"])
            state = app.invoke(AgentState(request=req_dict))
            pred_row = state.final_output or {"case_id": cid}
            results.append(
                evaluate_case(
                    store=store,
                    req=req_dict,
                    pred_row=pred_row,
                    agent_state=state,
                    ground_truth_row=gt_by_id.get(cid),
                )
            )
    finally:
        toolbelt.close()

    _write_reports(results, report_md, report_json, mode_label="full_agent_e2e")
    return results


def run_csv_evaluation(
    dataset_dir: Path,
    requests_csv: Path,
    predictions_csv: Path,
    report_md: Path,
    report_json: Path,
    ground_truth_csv: Path | None = None,
) -> list[dict[str, Any]]:
    """Evaluate a pre-generated predictions CSV against requests_csv."""
    store = DatasetStore(dataset_dir)
    reqs = pd.read_csv(requests_csv)
    preds = pd.read_csv(predictions_csv)
    pred_by_id = {str(r["case_id"]): r.to_dict() for _, r in preds.iterrows()}
    gt_by_id: dict[str, dict[str, Any]] = {}
    if ground_truth_csv and ground_truth_csv.exists():
        gt_df = pd.read_csv(ground_truth_csv)
        gt_by_id = {str(r["case_id"]): r.to_dict() for _, r in gt_df.iterrows()}

    results = []
    for _, req in reqs.iterrows():
        cid = str(req["case_id"])
        pred_row = pred_by_id.get(cid, {"case_id": cid})
        results.append(
            evaluate_case(
                store=store,
                req=req.to_dict(),
                pred_row=pred_row,
                ground_truth_row=gt_by_id.get(cid),
            )
        )

    _write_reports(results, report_md, report_json, mode_label="csv_predictions")
    return results


def main() -> None:
    repo_root = CODE_DIR.parent
    parser = argparse.ArgumentParser(description="Evaluate marketing decision agent.")
    parser.add_argument("--mode", choices=["csv", "agent"], default="csv")
    parser.add_argument("--dataset-dir", type=Path, default=repo_root / "dataset")
    parser.add_argument("--requests", type=Path, default=repo_root / "dataset" / "marketing_requests.csv")
    parser.add_argument("--predictions", type=Path, default=repo_root / "output.csv")
    parser.add_argument("--ground-truth", type=Path, default=None)
    parser.add_argument("--report", type=Path, default=EVAL_DIR / "evaluation.md")
    parser.add_argument("--report-json", type=Path, default=EVAL_DIR / "evaluation_results.json")
    args = parser.parse_args()

    if args.mode == "agent":
        results = run_agent_evaluation(
            dataset_dir=args.dataset_dir,
            requests_csv=args.requests,
            ground_truth_csv=args.ground_truth,
            report_md=args.report,
            report_json=args.report_json,
        )
    else:
        results = run_csv_evaluation(
            dataset_dir=args.dataset_dir,
            requests_csv=args.requests,
            predictions_csv=args.predictions,
            report_md=args.report,
            report_json=args.report_json,
            ground_truth_csv=args.ground_truth,
        )
    passed = sum(1 for r in results if r["verdict"] == "PASS")
    print(f"Evaluated {len(results)} cases ({args.mode}): {passed}/{len(results)} PASS -> {args.report}")


if __name__ == "__main__":
    main()
