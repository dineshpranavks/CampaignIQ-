"""Reusable, read-only CSV loader for marketing request datasets."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pandas as pd

REQUIRED_REQUEST_COLUMNS: tuple[str, ...] = (
    "case_id",
    "campaign_id",
    "question",
    "as_of",
    "decision_deadline",
    "budget_usd",
    "objective",
    "success_event",
    "outcome_value_usd",
    "incentive_cost_usd",
    "secondary_metric",
    "secondary_operator",
    "secondary_limit_pct",
)


class CSVValidationError(ValueError):
    """Raised when a marketing requests CSV fails schema or integrity checks."""


@dataclass(frozen=True)
class MarketingRequest:
    """Validated, immutable representation of a single marketing request row."""

    case_id: str
    campaign_id: str
    question: str
    as_of: str
    decision_deadline: str
    budget_usd: float
    objective: str
    success_event: str
    outcome_value_usd: float | None
    incentive_cost_usd: float | None
    secondary_metric: str
    secondary_operator: str
    secondary_limit_pct: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "case_id": self.case_id,
            "campaign_id": self.campaign_id,
            "question": self.question,
            "as_of": self.as_of,
            "decision_deadline": self.decision_deadline,
            "budget_usd": self.budget_usd,
            "objective": self.objective,
            "success_event": self.success_event,
            "outcome_value_usd": self.outcome_value_usd,
            "incentive_cost_usd": self.incentive_cost_usd,
            "secondary_metric": self.secondary_metric,
            "secondary_operator": self.secondary_operator,
            "secondary_limit_pct": self.secondary_limit_pct,
        }


def _to_optional_float(val: Any, field_name: str, case_id: str) -> float | None:
    if pd.isna(val) or str(val).strip() == "":
        return None
    try:
        return float(val)
    except (TypeError, ValueError) as exc:
        raise CSVValidationError(
            f"Malformed numeric value for {field_name} in {case_id}: {val!r}"
        ) from exc


def _to_required_float(val: Any, field_name: str, case_id: str) -> float:
    parsed = _to_optional_float(val, field_name, case_id)
    if parsed is None:
        raise CSVValidationError(f"Missing required numeric field {field_name} in {case_id}")
    return parsed


def _to_required_str(val: Any, field_name: str, row_idx: int) -> str:
    if pd.isna(val) or str(val).strip() == "":
        raise CSVValidationError(f"Missing required string field {field_name} at row {row_idx}")
    return str(val).strip()


def load_marketing_requests_df(csv_path: str | Path) -> pd.DataFrame:
    """Load marketing_requests.csv or sample_marketing_requests.csv with schema validation."""
    path = Path(csv_path)
    if not path.exists():
        raise FileNotFoundError(f"CSV file not found: {path}")

    df = pd.read_csv(path, dtype={"case_id": str, "campaign_id": str, "as_of": str, "decision_deadline": str})
    missing_cols = [c for c in REQUIRED_REQUEST_COLUMNS if c not in df.columns]
    if missing_cols:
        raise CSVValidationError(f"Missing required columns in {path.name}: {missing_cols}")

    if df["case_id"].duplicated().any():
        dups = df[df["case_id"].duplicated()]["case_id"].tolist()
        raise CSVValidationError(f"Duplicate case_id values found in {path.name}: {dups[:5]}")

    return df


def load_marketing_requests(csv_path: str | Path) -> list[MarketingRequest]:
    """Load and validate all rows into immutable MarketingRequest objects."""
    df = load_marketing_requests_df(csv_path)
    requests: list[MarketingRequest] = []

    for idx, row in df.iterrows():
        cid = _to_required_str(row["case_id"], "case_id", int(idx))
        budget = _to_required_float(row["budget_usd"], "budget_usd", cid)
        if budget < 0:
            raise CSVValidationError(f"Negative budget_usd ({budget}) in {cid}")

        sec_op = _to_required_str(row["secondary_operator"], "secondary_operator", int(idx))
        if sec_op not in ("<=", ">="):
            raise CSVValidationError(f"Invalid secondary_operator {sec_op!r} in {cid}")

        requests.append(
            MarketingRequest(
                case_id=cid,
                campaign_id=_to_required_str(row["campaign_id"], "campaign_id", int(idx)),
                question=_to_required_str(row["question"], "question", int(idx)),
                as_of=_to_required_str(row["as_of"], "as_of", int(idx)),
                decision_deadline=_to_required_str(row["decision_deadline"], "decision_deadline", int(idx)),
                budget_usd=budget,
                objective=_to_required_str(row["objective"], "objective", int(idx)),
                success_event=_to_required_str(row["success_event"], "success_event", int(idx)),
                outcome_value_usd=_to_optional_float(row["outcome_value_usd"], "outcome_value_usd", cid),
                incentive_cost_usd=_to_optional_float(row["incentive_cost_usd"], "incentive_cost_usd", cid),
                secondary_metric=_to_required_str(row["secondary_metric"], "secondary_metric", int(idx)),
                secondary_operator=sec_op,
                secondary_limit_pct=_to_required_float(row["secondary_limit_pct"], "secondary_limit_pct", cid),
            )
        )

    return requests
