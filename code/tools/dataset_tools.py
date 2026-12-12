"""Evidence retrieval and constraint-parsing tools for campaign budget planning."""

from __future__ import annotations

import datetime as dt
import math
import os
import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pandas as pd


@dataclass
class AdLimitInfo:
    """Resolved ad-level limit active at the decision cutoff."""

    limit_id: str
    scope_id: str
    ad_id: str
    max_spend_usd: float | None
    remaining_capacity: int | None
    effective_on: str
    reported_on: str
    reason: str
    is_indivisible: bool
    contribution_usd: float | None
    test_slot: dict[str, Any] | None


def parse_date(date_str: str | None) -> dt.date | None:
    """Parse an ISO YYYY-MM-DD date string."""
    if not date_str or pd.isna(date_str):
        return None
    return dt.date.fromisoformat(str(date_str).strip()[:10])


def format_ms_range(start_ms: int, end_ms: int) -> str:
    """Format millisecond bounds as MM:SS–MM:SS (with tenths when not whole seconds)."""

    def _fmt(ms: int) -> str:
        total_sec = ms / 1000.0
        mins = int(total_sec // 60)
        secs = total_sec - mins * 60
        if abs(secs - round(secs)) < 1e-6:
            return f"{mins:02d}:{int(round(secs)):02d}"
        return f"{mins:02d}:{secs:04.1f}"

    return f"{_fmt(start_ms)}–{_fmt(end_ms)}"


def parse_ad_limit_reason(reason: str) -> tuple[bool, float | None, dict[str, Any] | None]:
    """Extract structured booking and test-slot constraints from an ad_limits reason."""
    text = reason or ""
    low = text.lower()
    is_indivisible = ("indivisible" in low) or ("no partial" in low)

    contrib_match = re.search(
        r"contribution\s+(?:is\s+)?\$(\d+(?:\.\d+)?)", text, flags=re.IGNORECASE
    )
    contribution_usd = float(contrib_match.group(1)) if contrib_match else None

    test_slot: dict[str, Any] | None = None
    if any(k in low for k in ("media floor", "readout setup", "each arm must book", "test slot")):
        floor_m = re.search(r"media floor is \$(\d+(?:\.\d+)?)\s+for each arm", text, re.I)
        setup_m = re.search(r"readout setup is \$(\d+(?:\.\d+)?)\s+once", text, re.I)
        req_m = re.search(r"book (\d+)\s+distinct eligible", text, re.I)
        avail_m = re.search(r"with (\d+)\s+available per arm", text, re.I)
        per_day_m = re.search(r"and (\d+)\s+assigned per arm per day", text, re.I)
        review_m = re.search(r"Allow (\w+)\s+days? after delivery", text, re.I)
        slot_date_m = re.search(
            r"test slot is ([A-Z][a-z]+ \d{1,2}|\d{4}-\d{2}-\d{2})", text
        )
        word_to_int = {
            "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
            "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
        }
        review_days = None
        if review_m:
            rw = review_m.group(1).lower()
            review_days = int(rw) if rw.isdigit() else word_to_int.get(rw)

        test_slot = {
            "media_floor_per_arm": float(floor_m.group(1)) if floor_m else None,
            "setup_fee_usd": float(setup_m.group(1)) if setup_m else 0.0,
            "min_recipients_per_arm": int(req_m.group(1)) if req_m else None,
            "max_recipients_per_arm": int(avail_m.group(1)) if avail_m else None,
            "daily_capacity_per_arm": int(per_day_m.group(1)) if per_day_m else None,
            "review_days": review_days,
            "slot_start_text": slot_date_m.group(1) if slot_date_m else None,
        }

    return is_indivisible, contribution_usd, test_slot


class DatasetStore:
    """Cached SQLite + campaign brief store for fast, deterministic evidence lookup."""

    def __init__(self, dataset_dir: str | Path):
        self.dataset_dir = Path(dataset_dir)
        self.case_scopes = self._load_table("case_scopes")
        self.delivery_report = self._load_table("delivery_report")
        self.outcome_reports = self._load_table("outcome_reports")
        self.secondary_reports = self._load_table("secondary_reports")
        self.ad_limits = self._load_table("ad_limits")
        self.ads = self._load_table("ads")
        self.ab_tests = self._load_table("ab_tests")
        self.video_segment_metrics = self._load_table("video_segment_metrics")
        self._briefs_cache: dict[str, str] = {}

    def _load_table(self, name: str) -> pd.DataFrame:
        db_path = self.dataset_dir / f"{name}.sqlite"
        conn = sqlite3.connect(db_path)
        try:
            return pd.read_sql_query(f'SELECT * FROM "{name}"', conn)
        finally:
            conn.close()

    def get_campaign_brief(self, campaign_id: str) -> str:
        """Load the markdown brief for a campaign_id."""
        if campaign_id not in self._briefs_cache:
            brief_dir = self.dataset_dir / "campaign_briefs"
            # Files may be named <campaign_id>.md or <brand>.md with campaign_id inside
            direct = brief_dir / f"{campaign_id}.md"
            if direct.exists():
                self._briefs_cache[campaign_id] = direct.read_text(encoding="utf-8")
            else:
                found = ""
                for p in sorted(brief_dir.glob("*.md")):
                    txt = p.read_text(encoding="utf-8")
                    if campaign_id in txt:
                        found = txt
                        break
                self._briefs_cache[campaign_id] = found
        return self._briefs_cache[campaign_id]

    def get_case_scopes(self, case_id: str) -> pd.DataFrame:
        """Return all scopes for a given case_id."""
        return self.case_scopes[self.case_scopes["case_id"] == case_id].copy()

    def get_deliveries(self, scope_ids: list[str], as_of: str) -> pd.DataFrame:
        """Return deliveries for scope_ids on or before as_of."""
        if not scope_ids:
            return self.delivery_report.iloc[0:0].copy()
        mask = (
            self.delivery_report["scope_id"].isin(scope_ids)
            & (self.delivery_report["delivery_date"] <= as_of)
        )
        return self.delivery_report[mask].copy()

    def get_latest_outcomes(
        self, delivery_ids: list[str], event: str, as_of: str
    ) -> dict[str, dict[str, Any]]:
        """Return latest outcome_report per delivery_id for event at or before as_of."""
        if not delivery_ids:
            return {}
        mask = (
            self.outcome_reports["delivery_id"].isin(delivery_ids)
            & (self.outcome_reports["event"] == event)
            & (self.outcome_reports["reported_on"] <= as_of)
        )
        df = self.outcome_reports[mask].sort_values(["reported_on", "report_id"])
        res: dict[str, dict[str, Any]] = {}
        for did, grp in df.groupby("delivery_id"):
            row = grp.iloc[-1].to_dict()
            res[str(did)] = row
        return res

    def get_latest_secondary(
        self, delivery_ids: list[str], metric: str, as_of: str
    ) -> dict[str, dict[str, Any]]:
        """Return latest secondary_report per delivery_id for metric at or before as_of."""
        if not delivery_ids:
            return {}
        mask = (
            self.secondary_reports["delivery_id"].isin(delivery_ids)
            & (self.secondary_reports["metric"] == metric)
            & (self.secondary_reports["reported_on"] <= as_of)
        )
        df = self.secondary_reports[mask].sort_values(["reported_on", "report_id"])
        res: dict[str, dict[str, Any]] = {}
        for did, grp in df.groupby("delivery_id"):
            row = grp.iloc[-1].to_dict()
            res[str(did)] = row
        return res

    def get_active_ad_limits(
        self, scope_ids: list[str], as_of: str
    ) -> dict[tuple[str, str], AdLimitInfo]:
        """Return the latest active ad_limit per (scope_id, ad_id) at as_of."""
        if not scope_ids:
            return {}
        mask = (
            self.ad_limits["scope_id"].isin(scope_ids)
            & (self.ad_limits["reported_on"] <= as_of)
            & (self.ad_limits["effective_on"] <= as_of)
        )
        df = self.ad_limits[mask].sort_values(
            ["effective_on", "reported_on", "limit_id"]
        )
        res: dict[tuple[str, str], AdLimitInfo] = {}
        for (sid, aid), grp in df.groupby(["scope_id", "ad_id"]):
            row = grp.iloc[-1]
            max_sp = None if pd.isna(row["max_spend_usd"]) else float(row["max_spend_usd"])
            rem_cap = None if pd.isna(row["remaining_capacity"]) else int(row["remaining_capacity"])
            is_indiv, contrib, test_slot = parse_ad_limit_reason(str(row["reason"]))
            res[(str(sid), str(aid))] = AdLimitInfo(
                limit_id=str(row["limit_id"]),
                scope_id=str(sid),
                ad_id=str(aid),
                max_spend_usd=max_sp,
                remaining_capacity=rem_cap,
                effective_on=str(row["effective_on"]),
                reported_on=str(row["reported_on"]),
                reason=str(row["reason"]),
                is_indivisible=is_indiv,
                contribution_usd=contrib,
                test_slot=test_slot,
            )
        return res

    def get_ab_tests(self, delivery_ids: list[str], as_of: str) -> pd.DataFrame:
        """Return ab_tests rows linked to delivery_ids and reported by as_of."""
        if not delivery_ids:
            return self.ab_tests.iloc[0:0].copy()
        comp_ids = self.ab_tests[
            (self.ab_tests["delivery_id"].isin(delivery_ids))
            & (self.ab_tests["reported_on"] <= as_of)
        ]["comparison_id"].unique().tolist()
        if not comp_ids:
            return self.ab_tests.iloc[0:0].copy()
        return self.ab_tests[
            (self.ab_tests["comparison_id"].isin(comp_ids))
            & (self.ab_tests["reported_on"] <= as_of)
        ].copy()

    def get_video_segments(self, delivery_ids: list[str], as_of: str) -> pd.DataFrame:
        """Return video_segment_metrics for delivery_ids reported by as_of."""
        if not delivery_ids:
            return self.video_segment_metrics.iloc[0:0].copy()
        mask = (
            self.video_segment_metrics["delivery_id"].isin(delivery_ids)
            & (self.video_segment_metrics["reported_on"] <= as_of)
        )
        return self.video_segment_metrics[mask].sort_values(
            ["delivery_id", "segment_start_ms"]
        ).copy()

    def get_campaign_ads(self, campaign_id: str) -> pd.DataFrame:
        """Return all campaign and peer ads for campaign_id."""
        return self.ads[self.ads["campaign_id"] == campaign_id].copy()
