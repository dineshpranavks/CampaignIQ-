"""Marketing analytics, comparison, allocation, and validation services."""

from services.allocation import AllocationCandidate, AllocationPlan, allocate_budget
from services.comparison import (
    ABTestAnalysis,
    AdComparisonResult,
    ArmMetrics,
    analyze_ab_test,
    compare_ads,
)
from services.metrics import (
    MetricValue,
    PairPerformance,
    TrendAnalysis,
    analyze_delivery_pair,
    analyze_time_series_trends,
    click_through_rate,
    conversion_rate,
    cost_per_click,
    cost_per_outcome,
    interpret_objective_and_guardrail,
    net_value,
    secondary_rate,
    wilson_confidence_interval,
)
from services.validation import PlanValidationResult, validate_decision_plan

__all__ = [
    "ABTestAnalysis",
    "AdComparisonResult",
    "AllocationCandidate",
    "AllocationPlan",
    "ArmMetrics",
    "MetricValue",
    "PairPerformance",
    "PlanValidationResult",
    "TrendAnalysis",
    "allocate_budget",
    "analyze_ab_test",
    "analyze_delivery_pair",
    "analyze_time_series_trends",
    "click_through_rate",
    "compare_ads",
    "conversion_rate",
    "cost_per_click",
    "cost_per_outcome",
    "interpret_objective_and_guardrail",
    "net_value",
    "secondary_rate",
    "validate_decision_plan",
    "wilson_confidence_interval",
]
