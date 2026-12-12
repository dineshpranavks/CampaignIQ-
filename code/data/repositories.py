"""Repository pattern modules for all campaign, delivery, outcome, and test entities."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from data.db import DatabaseManager


def _placeholders(items: list[str]) -> str:
    return ",".join(["?"] * len(items))


class CampaignRepository:
    """Retrieves campaign brief markdown content from dataset/campaign_briefs/."""

    def __init__(self, dataset_dir: str | Path):
        self.briefs_dir = Path(dataset_dir) / "campaign_briefs"
        self._cache: dict[str, dict[str, Any]] = {}

    def get_brief(self, campaign_id: str) -> dict[str, Any]:
        """Return brief metadata and markdown text for campaign_id."""
        if campaign_id in self._cache:
            return self._cache[campaign_id]

        direct = self.briefs_dir / f"{campaign_id}.md"
        if direct.exists():
            text = direct.read_text(encoding="utf-8")
            result = {"campaign_id": campaign_id, "brief_path": str(direct), "content": text}
            self._cache[campaign_id] = result
            return result

        for p in sorted(self.briefs_dir.glob("*.md")):
            text = p.read_text(encoding="utf-8")
            if re.search(rf"\b{re.escape(campaign_id)}\b", text):
                title = text.splitlines()[0].lstrip("# ").strip() if text else campaign_id
                result = {
                    "campaign_id": campaign_id,
                    "brief_path": str(p),
                    "title": title,
                    "content": text,
                }
                self._cache[campaign_id] = result
                return result

        return {"campaign_id": campaign_id, "brief_path": None, "title": None, "content": ""}


class AdvertisementRepository:
    """Queries ads.sqlite and resolves media asset paths on disk."""

    def __init__(self, db: DatabaseManager, dataset_dir: str | Path):
        self.db = db
        self.dataset_dir = Path(dataset_dir)

    def _enrich_media(self, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        for r in rows:
            mp = str(r.get("media_path") or "")
            if mp:
                full = self.dataset_dir / mp
                r["media_exists"] = full.exists()
                r["media_full_path"] = str(full) if full.exists() else None
            else:
                r["media_exists"] = False
                r["media_full_path"] = None
        return rows

    def get_by_campaign(self, campaign_id: str) -> list[dict[str, Any]]:
        rows = self.db.query_rows(
            "ads",
            "SELECT * FROM ads WHERE campaign_id = ? ORDER BY ad_source, ad_id",
            (campaign_id,),
        )
        return self._enrich_media(rows)

    def get_by_ids(self, ad_ids: list[str]) -> list[dict[str, Any]]:
        if not ad_ids:
            return []
        ph = _placeholders(ad_ids)
        rows = self.db.query_rows(
            "ads", f"SELECT * FROM ads WHERE ad_id IN ({ph}) ORDER BY ad_id", ad_ids
        )
        return self._enrich_media(rows)


class ScopeRepository:
    """Queries case_scopes.sqlite for market, audience, placement, and spend caps."""

    def __init__(self, db: DatabaseManager):
        self.db = db

    def get_by_case(self, case_id: str) -> list[dict[str, Any]]:
        return self.db.query_rows(
            "case_scopes",
            "SELECT * FROM case_scopes WHERE case_id = ? ORDER BY eligible DESC, scope_id",
            (case_id,),
        )

    def get_peer_scopes(self) -> list[dict[str, Any]]:
        return self.db.query_rows(
            "case_scopes",
            "SELECT * FROM case_scopes WHERE case_id IS NULL ORDER BY scope_id",
        )


class DeliveryRepository:
    """Queries delivery_report.sqlite with strict delivery_date <= as_of filtering."""

    def __init__(self, db: DatabaseManager):
        self.db = db

    def get_by_scopes(self, scope_ids: list[str], as_of: str) -> list[dict[str, Any]]:
        if not scope_ids:
            return []
        ph = _placeholders(scope_ids)
        return self.db.query_rows(
            "delivery_report",
            f"SELECT * FROM delivery_report WHERE scope_id IN ({ph}) AND delivery_date <= ? "
            "ORDER BY delivery_date, delivery_id",
            [*scope_ids, as_of],
        )


class OutcomeRepository:
    """Queries outcome_reports.sqlite with reported_on <= as_of and latest-snapshot resolution."""

    def __init__(self, db: DatabaseManager):
        self.db = db

    def get_reports(
        self, delivery_ids: list[str], as_of: str, event: str | None = None
    ) -> list[dict[str, Any]]:
        if not delivery_ids:
            return []
        ph = _placeholders(delivery_ids)
        if event is not None:
            return self.db.query_rows(
                "outcome_reports",
                f"SELECT * FROM outcome_reports WHERE delivery_id IN ({ph}) "
                "AND event = ? AND reported_on <= ? ORDER BY reported_on, report_id",
                [*delivery_ids, event, as_of],
            )
        return self.db.query_rows(
            "outcome_reports",
            f"SELECT * FROM outcome_reports WHERE delivery_id IN ({ph}) "
            "AND reported_on <= ? ORDER BY reported_on, report_id",
            [*delivery_ids, as_of],
        )

    def get_latest_by_delivery(
        self, delivery_ids: list[str], event: str, as_of: str
    ) -> dict[str, dict[str, Any]]:
        rows = self.get_reports(delivery_ids, as_of, event=event)
        latest: dict[str, dict[str, Any]] = {}
        for r in rows:
            latest[str(r["delivery_id"])] = r
        return latest


class SecondaryMetricsRepository:
    """Queries secondary_reports.sqlite with reported_on <= as_of and latest-snapshot resolution."""

    def __init__(self, db: DatabaseManager):
        self.db = db

    def get_reports(
        self, delivery_ids: list[str], as_of: str, metric: str | None = None
    ) -> list[dict[str, Any]]:
        if not delivery_ids:
            return []
        ph = _placeholders(delivery_ids)
        if metric is not None:
            return self.db.query_rows(
                "secondary_reports",
                f"SELECT * FROM secondary_reports WHERE delivery_id IN ({ph}) "
                "AND metric = ? AND reported_on <= ? ORDER BY reported_on, report_id",
                [*delivery_ids, metric, as_of],
            )
        return self.db.query_rows(
            "secondary_reports",
            f"SELECT * FROM secondary_reports WHERE delivery_id IN ({ph}) "
            "AND reported_on <= ? ORDER BY reported_on, report_id",
            [*delivery_ids, as_of],
        )

    def get_latest_by_delivery(
        self, delivery_ids: list[str], metric: str, as_of: str
    ) -> dict[str, dict[str, Any]]:
        rows = self.get_reports(delivery_ids, as_of, metric=metric)
        latest: dict[str, dict[str, Any]] = {}
        for r in rows:
            latest[str(r["delivery_id"])] = r
        return latest


class AdLimitRepository:
    """Queries ad_limits.sqlite enforcing reported_on <= as_of and effective_on <= as_of."""

    def __init__(self, db: DatabaseManager):
        self.db = db

    def get_active_by_scopes(
        self, scope_ids: list[str], as_of: str
    ) -> dict[tuple[str, str], dict[str, Any]]:
        if not scope_ids:
            return {}
        ph = _placeholders(scope_ids)
        rows = self.db.query_rows(
            "ad_limits",
            f"SELECT * FROM ad_limits WHERE scope_id IN ({ph}) "
            "AND reported_on <= ? AND effective_on <= ? "
            "ORDER BY effective_on, reported_on, limit_id",
            [*scope_ids, as_of, as_of],
        )
        latest: dict[tuple[str, str], dict[str, Any]] = {}
        for r in rows:
            latest[(str(r["scope_id"]), str(r["ad_id"]))] = r
        return latest


class ABTestRepository:
    """Queries ab_tests.sqlite for completed comparisons reported by as_of."""

    def __init__(self, db: DatabaseManager):
        self.db = db

    def get_by_deliveries(self, delivery_ids: list[str], as_of: str) -> list[dict[str, Any]]:
        if not delivery_ids:
            return []
        ph = _placeholders(delivery_ids)
        comp_rows = self.db.query_rows(
            "ab_tests",
            f"SELECT DISTINCT comparison_id FROM ab_tests "
            f"WHERE delivery_id IN ({ph}) AND reported_on <= ?",
            [*delivery_ids, as_of],
        )
        comp_ids = [str(r["comparison_id"]) for r in comp_rows]
        if not comp_ids:
            return []
        cph = _placeholders(comp_ids)
        return self.db.query_rows(
            "ab_tests",
            f"SELECT * FROM ab_tests WHERE comparison_id IN ({cph}) AND reported_on <= ? "
            "ORDER BY comparison_id, arm_id, delivery_id",
            [*comp_ids, as_of],
        )


class VideoSegmentRepository:
    """Queries video_segment_metrics.sqlite for video segments reported by as_of."""

    def __init__(self, db: DatabaseManager):
        self.db = db

    def get_by_deliveries(self, delivery_ids: list[str], as_of: str) -> list[dict[str, Any]]:
        if not delivery_ids:
            return []
        ph = _placeholders(delivery_ids)
        return self.db.query_rows(
            "video_segment_metrics",
            f"SELECT * FROM video_segment_metrics WHERE delivery_id IN ({ph}) "
            "AND reported_on <= ? ORDER BY delivery_id, segment_start_ms",
            [*delivery_ids, as_of],
        )
