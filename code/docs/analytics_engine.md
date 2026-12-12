# Marketing Analytics & Performance Analysis Engine (Stage 3)

## 1. Module Overview

- `code/services/metrics.py`: Core funnel, primary, and secondary metric formulas, objective/guardrail interpretation, multi-delivery `(ad_id, scope_id)` aggregation (`analyze_delivery_pair`), Wilson 95% confidence intervals, and chronological trend/anomaly detection (`analyze_time_series_trends`).
- `code/services/comparison.py`: Condition-aware ad-to-ad comparisons (`compare_ads`) and pooled A/B test statistical analysis (`analyze_ab_test`).
- `code/tests/test_analytics_engine.py`: Unit tests covering synthetic edge cases and real repository cases (`case_01`, `case_189`).

---

## 2. Metric Formulas & Edge-Case Handling

| Metric | Formula | Zero Denominator | Missing / Pending |
| --- | --- | --- | --- |
| Click-Through Rate (`ctr`) | `100 * clicks / impressions` (%) | `status="unavailable", value=None` | `status="pending", value=None` |
| Conversion Rate (`conversion_rate`) | `100 * qualifying_outcomes / clicks` (%) | `status="unavailable", value=None` | `status="pending", value=None` |
| Cost Per Click (`cpc`) | `spend_usd / clicks` (USD) | `status="unavailable", value=None` | `status="pending", value=None` |
| Cost Per Outcome (`cost_per_outcome`) | `spend_usd / qualifying_outcomes` (USD) | `status="unavailable", value=None` | `status="pending", value=None` |
| Net Value (`net_value`) | `outcomes * (outcome_value_usd - incentive_cost_usd) - spend_usd` (USD) | N/A | `status="pending", value=None` |
| Secondary Rate | `100 * numerator / denominator` (%) | `status="unavailable", value=None` | `status="pending", value=None` |
| Wilson 95% CI | Binomial Wilson score interval (`z = 1.96`) | `None` | `None` |

---

## 3. Comparison & Statistical Methodology

1. **Condition Compatibility (`compare_ads`)**: Checks that compared ads share compatible `country`, `region`, `platform`, `channel`, `audience`, and `window_days`. Incompatible comparisons are flagged (`compatible=False`) and do not declare a winner.
2. **Guardrail-First Winner Selection**: An ad cannot win if its secondary metric is `pending`, `unavailable`, or fails `secondary_operator` (`<=` or `>=`) against `secondary_limit_pct`.
3. **A/B Test Statistical Analysis (`analyze_ab_test`)**:
   - Pools deliveries per `arm_id` and records `sample_size` and `window_days`.
   - Computes Wilson 95% confidence intervals on each arm's secondary rate.
   - Runs a two-sided two-proportion z-test (`_two_proportion_z_test`) only when both arms are `confirmed` and have `denominator >= 20`. Otherwise reports `statistical_significance="insufficient_evidence"`.

---

## 4. Trend & Anomaly Detection (`analyze_time_series_trends`)

Orders deliveries chronologically to classify efficiency (`cost_per_outcome`) as `improving` (`<= -5%`), `declining` (`>= +5%`), `stable`, or `insufficient_data` (`< 2` settled deliveries), while counting incomplete/pending reports and flagging zero-outcome positive-spend anomalies.
