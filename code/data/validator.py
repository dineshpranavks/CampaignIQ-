"""Data integrity and temporal-consistency validation helpers."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class ValidationReport:
    """Structured validation result for a case's retrieved evidence."""

    is_valid: bool
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def validate_case_evidence(
    request: dict[str, Any],
    scopes: list[dict[str, Any]],
    ads: list[dict[str, Any]],
    deliveries: list[dict[str, Any]],
    outcomes_by_delivery: dict[str, dict[str, Any]],
    secondary_by_delivery: dict[str, dict[str, Any]],
    ad_limits: dict[tuple[str, str], dict[str, Any]],
) -> ValidationReport:
    """Validate identifiers, references, timestamps, numeric ranges, and report coverage."""
    errors: list[str] = []
    warnings: list[str] = []

    cid = str(request.get("case_id") or "").strip()
    as_of = str(request.get("as_of") or "").strip()
    if not cid or not as_of:
        errors.append("Missing required case_id or as_of on marketing request.")

    budget = request.get("budget_usd")
    if budget is None or float(budget) < 0:
        errors.append(f"Invalid budget_usd: {budget!r}")

    # Check scope IDs and duplicates
    scope_ids = [str(s["scope_id"]) for s in scopes if s.get("scope_id")]
    if len(scope_ids) != len(scopes):
        errors.append("One or more scopes are missing scope_id.")
    if len(set(scope_ids)) != len(scope_ids):
        errors.append("Duplicate scope_id detected in case_scopes.")

    scope_set = set(scope_ids)
    ad_set = {str(a["ad_id"]) for a in ads if a.get("ad_id")}

    # Check deliveries
    seen_deliv: set[str] = set()
    for d in deliveries:
        did = str(d.get("delivery_id") or "")
        if not did:
            errors.append("Delivery row missing delivery_id.")
            continue
        if did in seen_deliv:
            errors.append(f"Duplicate delivery_id: {did}")
        seen_deliv.add(did)

        if str(d.get("scope_id")) not in scope_set:
            errors.append(f"Delivery {did} references unknown scope_id {d.get('scope_id')}.")
        if str(d.get("ad_id")) not in ad_set:
            warnings.append(f"Delivery {did} references ad_id {d.get('ad_id')} outside campaign ads.")
        if str(d.get("delivery_date") or "") > as_of:
            errors.append(f"Temporal violation: delivery {did} date > as_of ({as_of}).")
        if float(d.get("spend_usd", -1)) < 0:
            errors.append(f"Negative spend_usd on delivery {did}.")

        # Report coverage & timestamp consistency
        out = outcomes_by_delivery.get(did)
        if out is None:
            warnings.append(f"Missing outcome report for delivery {did} at {as_of}.")
        else:
            if str(out.get("reported_on") or "") > as_of:
                errors.append(f"Temporal violation: outcome report for {did} > {as_of}.")
            settles = out.get("settles_on")
            if settles is not None and str(settles) < str(out.get("reported_on")):
                errors.append(f"Inconsistent timestamps: settles_on < reported_on for {did}.")

        sec = secondary_by_delivery.get(did)
        if sec is None:
            warnings.append(f"Missing secondary report for delivery {did} at {as_of}.")
        else:
            if str(sec.get("reported_on") or "") > as_of:
                errors.append(f"Temporal violation: secondary report for {did} > {as_of}.")
            den = sec.get("denominator")
            if den is not None and int(den) <= 0:
                warnings.append(f"Zero/non-positive denominator in secondary report for {did}.")

    for (sid, aid), lim in ad_limits.items():
        if sid not in scope_set:
            errors.append(f"Ad limit references unknown scope_id {sid}.")
        if str(lim.get("reported_on") or "") > as_of or str(lim.get("effective_on") or "") > as_of:
            errors.append(f"Temporal violation in ad_limit for ({sid}, {aid}).")

    # Missing media check
    for a in ads:
        if a.get("media_path") and not a.get("media_exists"):
            warnings.append(f"Media file missing on disk for {a.get('ad_id')}: {a.get('media_path')}")

    return ValidationReport(is_valid=len(errors) == 0, warnings=warnings, errors=errors)
