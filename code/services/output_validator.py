"""Independent output.csv structural and constraint validator."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pandas as pd

from agent.models import CampaignDecisionOutput
from services.validation import validate_decision_plan
from tools.dataset_tools import DatasetStore

REQUIRED_OUTPUT_COLUMNS: list[str] = [
    "case_id",
    "allocations_json",
    "unallocated_budget_usd",
    "decision_metrics_json",
    "creative_recommendations_json",
    "comparisons_json",
    "evidence_refs_json",
    "rationale",
]


@dataclass
class OutputValidationSummary:
    is_valid: bool
    total_expected: int
    total_actual: int
    header_ok: bool
    duplicate_case_ids: list[str] = field(default_factory=list)
    missing_case_ids: list[str] = field(default_factory=list)
    extra_case_ids: list[str] = field(default_factory=list)
    case_errors: dict[str, list[str]] = field(default_factory=dict)


def validate_output_csv(
    dataset_dir: str | Path,
    requests_csv: str | Path,
    output_csv: str | Path,
    report_md: str | Path | None = None,
) -> OutputValidationSummary:
    """Independently validate output.csv structure, JSON fields, budget, and constraints."""
    reqs = pd.read_csv(requests_csv)
    out = pd.read_csv(output_csv)

    header_ok = list(out.columns) == REQUIRED_OUTPUT_COLUMNS
    expected_ids = reqs["case_id"].astype(str).tolist()
    actual_ids = out["case_id"].astype(str).tolist() if "case_id" in out.columns else []

    dups = out[out["case_id"].duplicated()]["case_id"].astype(str).tolist() if "case_id" in out.columns else []
    missing = sorted(set(expected_ids) - set(actual_ids))
    extra = sorted(set(actual_ids) - set(expected_ids))

    store = DatasetStore(dataset_dir)
    req_by_id = {str(r["case_id"]): r.to_dict() for _, r in reqs.iterrows()}
    case_errors: dict[str, list[str]] = {}

    for _, row in out.iterrows():
        cid = str(row.get("case_id", ""))
        req = req_by_id.get(cid)
        if req is None:
            continue
        errs: list[str] = []
        try:
            allocs = json.loads(str(row["allocations_json"]))
            dm_list = json.loads(str(row["decision_metrics_json"]))
            cr_list = json.loads(str(row["creative_recommendations_json"]))
            cmp_list = json.loads(str(row["comparisons_json"]))
            ev_list = json.loads(str(row["evidence_refs_json"]))
            CampaignDecisionOutput(
                case_id=cid,
                allocations=allocs,
                unallocated_budget_usd=float(row["unallocated_budget_usd"]),
                decision_metrics=dm_list,
                creative_recommendations=cr_list,
                comparisons=cmp_list,
                evidence_refs=ev_list,
                rationale=str(row["rationale"]),
            )
        except Exception as exc:
            errs.append(f"Schema/JSON error: {exc}")
            case_errors[cid] = errs
            continue

        scopes_df = store.get_case_scopes(cid)
        elig_map = {
            str(s["scope_id"]): (
                float(s["max_spend_usd"]) if pd.notna(s["max_spend_usd"]) else float(req["budget_usd"])
            )
            for _, s in scopes_df[scopes_df["eligible"] == 1].iterrows()
        }
        all_sids = scopes_df["scope_id"].astype(str).tolist()
        active_limits = {
            k: float(v.max_spend_usd)
            for k, v in store.get_active_ad_limits(all_sids, str(req["as_of"])).items()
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
            unallocated_budget_usd=float(row["unallocated_budget_usd"]),
            decision_metrics=dm_list,
            evidence_refs=ev_list,
            eligible_scopes=elig_map,
            active_ad_limits=active_limits,
            valid_ads=camp_ads,
        )
        if not val_res.is_valid:
            case_errors[cid] = val_res.errors

    is_valid = (
        header_ok
        and len(dups) == 0
        and len(missing) == 0
        and len(extra) == 0
        and len(case_errors) == 0
        and len(out) == len(reqs)
    )
    summary = OutputValidationSummary(
        is_valid=is_valid,
        total_expected=len(reqs),
        total_actual=len(out),
        header_ok=header_ok,
        duplicate_case_ids=dups,
        missing_case_ids=missing,
        extra_case_ids=extra,
        case_errors=case_errors,
    )

    if report_md is not None:
        rep_path = Path(report_md)
        rep_path.parent.mkdir(parents=True, exist_ok=True)
        lines = [
            "# Output CSV Independent Validation Report",
            "",
            f"- **Overall Valid**: `{summary.is_valid}`",
            f"- **Header Exact Match**: `{summary.header_ok}`",
            f"- **Row Count**: `{summary.total_actual}` / `{summary.total_expected}`",
            f"- **Duplicate case_ids**: `{len(summary.duplicate_case_ids)}`",
            f"- **Missing case_ids**: `{len(summary.missing_case_ids)}`",
            f"- **Extra case_ids**: `{len(summary.extra_case_ids)}`",
            f"- **Cases with Constraint/Schema Errors**: `{len(summary.case_errors)}`",
            "",
        ]
        if summary.case_errors:
            lines.append("## Case Errors")
            for cid, errs in summary.case_errors.items():
                lines.append(f"- `{cid}`: {'; '.join(errs)}")
        else:
            lines.append("All rows passed schema, JSON, budget, cap, eligibility, guardrail, and evidence checks.")
        rep_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    return summary
