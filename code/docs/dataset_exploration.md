# Dataset & Repository Exploration (Stage 1)

## 1. Repository Overview

- **Repository**: `hackerrank-orchestrate-december26` ("Are the Campaigns Working?")
- **Top-Level Documentation**:
  - `README.md`: Quick start, dataset inventory, output schema, evaluation & packaging instructions.
  - `AGENTS.md`: Submission checks, `as_of` cutoff rules, append-only `log.txt` transcript format, and packaging rules.
  - `problem_statement.md`: Full challenge contract, A/B comparison rules, creative/peer ad rules, evaluator requirements, and token usage reporting requirements.
  - `SUBMISSION.md` & `agent_trace_instructions.md`: Submission packaging and coding-session trace export instructions.
- **Starter & Implementation Layout**:
  - `dataset/`: Read-only input CSVs, 8 SQLite databases, 30 campaign brief markdown files (`dataset/campaign_briefs/`), and 88 media assets (`dataset/media/`).
  - `code/`: Solution directory containing `main.py`, `tools.py`, `planner.py`, `README.md`, `requirements.txt`, and `evaluation/` (`main.py`, `evaluation.md`, `usage_report.md`, `traces.jsonl`).
- **Submission & Transcript Requirements**:
  - Generate `output.csv` at the repository root with 500 scored rows matching the 8-column contract.
  - Package `code.zip` containing runnable agent, evaluator, `evaluation/evaluation.md` (one verdict per scored `case_id`), scored agent traces, and `evaluation/usage_report.md`.
  - Maintain an append-only `log.txt` beside `AGENTS.md` with `SESSION START` and per-turn entries (`User Prompt`, `Agent Response Summary`, `Actions`, `Context`), plus `agent-trace.zip` in `chat_transcript.zip`.

---

## 2. Dataset Inventory

| File / Folder | Format | Records / Count | Purpose |
| --- | --- | --- | --- |
| `dataset/marketing_requests.csv` | CSV | 500 rows, 13 cols | Scored marketing requests across 30 campaigns |
| `dataset/sample_marketing_requests.csv` | CSV | 37 rows, 13 cols | Sample requests for development and validation |
| `dataset/sample_output.csv` | CSV | 37 rows, 8 cols | Worked reference plans matched by `case_id` |
| `dataset/output.csv` | CSV | 0 rows, 8 cols | Blank header template for submission |
| `dataset/campaign_briefs/*.md` | Markdown | 30 files | Campaign goals, qualifying outcomes, budgets, deadlines |
| `dataset/ads.sqlite` | SQLite | 221 rows (`ads`) | Client (`campaign`) and competitor (`peer`) ad creatives |
| `dataset/case_scopes.sqlite` | SQLite | 1,239 rows (`case_scopes`) | Market, audience, placement, eligibility, and scope spend caps |
| `dataset/delivery_report.sqlite` | SQLite | 2,155 rows (`delivery_report`) | Historical ad deliveries, dates, impressions, clicks, spend |
| `dataset/outcome_reports.sqlite` | SQLite | 4,571 rows (`outcome_reports`) | Funnel and outcome counts, `reported_on`, `settles_on` |
| `dataset/secondary_reports.sqlite` | SQLite | 2,193 rows (`secondary_reports`) | Secondary metric numerators, denominators, windows, `settles_on` |
| `dataset/ad_limits.sqlite` | SQLite | 792 rows (`ad_limits`) | Ad-specific spend/capacity limits, `effective_on`, `reason` |
| `dataset/ab_tests.sqlite` | SQLite | 210 rows (`ab_tests`) | Completed A/B comparisons (`98` unique `comparison_id`s) |
| `dataset/video_segment_metrics.sqlite` | SQLite | 594 rows (`video_segment_metrics`) | Timestamped playback & CTA click engagement for video deliveries |
| `dataset/media/` | `.jpg`, `.mp4` | 88 files across 39 brand dirs | Creative image stills (`60`) and videos (`28`) |

---

## 3. CSV Schemas

### `dataset/marketing_requests.csv` (500 rows, 0 duplicate rows, 0 duplicate `case_id`s)
- **Purpose**: Scored client budget-allocation requests.
- **Columns & Types**:
  - `case_id` (`str`, 0 nulls, 500 unique): Primary request identifier (`case_36`..`case_639`).
  - `campaign_id` (`str`, 0 nulls, 30 unique): Links to `campaign_briefs/` and `ads.campaign_id`.
  - `question` (`str`, 0 nulls, 329 unique): Natural-language decision prompt, constraints, and test parameters.
  - `as_of` (`str`, 0 nulls, 133 unique): ISO date cutoff for historical evidence.
  - `decision_deadline` (`str`, 0 nulls, 133 unique): Target decision date.
  - `budget_usd` (`int64`, 0 nulls, 18 unique): Available budget in USD.
  - `objective` (`str`, 0 nulls, 3 unique): `cost_per_outcome` (418), `net_value` (52), `max_confirmed_outcomes` (30).
  - `success_event` (`str`, 0 nulls, 30 unique): Target outcome event in `outcome_reports.event`.
  - `outcome_value_usd` (`float64`, 464 nulls, 2 unique): Per-outcome value for `net_value` cases (when not specified per-ad in `ad_limits.reason` or `question`).
  - `incentive_cost_usd` (`float64`, 490 nulls, 9 unique): Per-outcome incentive cost deducted in `net_value`.
  - `secondary_metric` (`str`, 0 nulls, 33 unique): Guardrail metric in `secondary_reports.metric`.
  - `secondary_operator` (`str`, 0 nulls, 2 unique): `<=` (490) or `>=` (10).
  - `secondary_limit_pct` (`int64`, 0 nulls, 16 unique): Guardrail threshold percentage.
- **Representative Record**: `case_36` (`campaign_02`, `as_of=2026-12-16`, `budget_usd=125`, `objective=net_value`, `success_event=net_fulfilled_featured_apple_unit`, `secondary_metric=late_gift_fulfillment_rate <= 6`).

### `dataset/sample_marketing_requests.csv` (37 rows, 0 duplicates)
- **Purpose**: Worked sample requests with identical 13-column schema (`budget_usd` and `secondary_limit_pct` parsed as `float64`; `outcome_value_usd` has 35 nulls; `incentive_cost_usd` has 37 nulls).
- **Representative Record**: `case_01` (`campaign_03`, `as_of=2026-06-05`, `budget_usd=180.0`, `objective=cost_per_outcome`, `success_event=first_fulfilled_attributed_app_order`, `secondary_metric=seven_day_uninstall_rate <= 10.0`).

### `dataset/sample_output.csv` (37 rows, 0 duplicates) & `dataset/output.csv` (0 rows template)
- **Purpose**: Expected 8-column output schema (`case_id`, `allocations_json`, `unallocated_budget_usd`, `decision_metrics_json`, `creative_recommendations_json`, `comparisons_json`, `evidence_refs_json`, `rationale`).

---

## 4. SQLite Database Schemas

1. **`ads.sqlite` -> `ads` (221 rows)**
   - **PK**: `ad_id`; **Unique**: `(campaign_id, ad_id)`.
   - **Columns**: `ad_id` (`str`), `campaign_id` (`str`, 30 unique), `ad_copy` (`str`, 3 nulls), `cta` (`str`, 18 nulls), `media_path` (`str`, 0 nulls, 81 unique), `ad_source` (`str`: `'campaign'` or `'peer'`), `brand` (`str`, 40 unique).
2. **`case_scopes.sqlite` -> `case_scopes` (1,239 rows)**
   - **PK**: `scope_id`.
   - **Columns**: `scope_id` (`str`), `case_id` (`str`, 45 nulls for peer scopes), `country` (`str`), `region` (`str`), `audience` (`str`), `platform` (`str`), `channel` (`str`), `device` (`str`), `os` (`str`), `language` (`str`, 2 nulls), `age_band` (`str`), `eligible` (`float64`/int `0` or `1`, 45 nulls), `max_spend_usd` (`float64`, 593 nulls).
3. **`delivery_report.sqlite` -> `delivery_report` (2,155 rows)**
   - **PK**: `delivery_id`; **FKs**: `scope_id -> case_scopes.scope_id`, `ad_id -> ads.ad_id`.
   - **Columns**: `delivery_id`, `scope_id`, `delivery_date`, `impressions`, `clicks`, `interactions`, `video_starts` (1,252 nulls), `spend_usd`, `ad_id`.
4. **`outcome_reports.sqlite` -> `outcome_reports` (4,571 rows)**
   - **PK**: `report_id`; **Unique**: `(delivery_id, event, reported_on)`; **FK**: `delivery_id -> delivery_report.delivery_id`.
   - **Columns**: `report_id`, `delivery_id`, `event`, `stage` (`'funnel'` or `'outcome'`), `count` (62 nulls when pending), `reported_on`, `settles_on` (4,509 nulls), `measurement_definition` (4,049 nulls).
5. **`secondary_reports.sqlite` -> `secondary_reports` (2,193 rows)**
   - **PK**: `report_id`; **Unique**: `(delivery_id, metric, reported_on)`; **FK**: `delivery_id -> delivery_report.delivery_id`.
   - **Columns**: `report_id`, `delivery_id`, `metric`, `numerator` (77 nulls when pending), `denominator` (`int64`, 0 nulls), `window_days`, `reported_on`, `settles_on` (2,116 nulls).
6. **`ad_limits.sqlite` -> `ad_limits` (792 rows)**
   - **PK**: `limit_id`; **FKs**: `scope_id -> case_scopes.scope_id`, `ad_id -> ads.ad_id`.
   - **Columns**: `limit_id`, `scope_id`, `ad_id`, `max_spend_usd` (0 nulls), `remaining_capacity` (774 nulls), `effective_on`, `reported_on`, `reason`.
7. **`ab_tests.sqlite` -> `ab_tests` (210 rows)**
   - **PK**: `(comparison_id, arm_id, delivery_id)`; **FK**: `delivery_id -> delivery_report.delivery_id`.
   - **Columns**: `comparison_id` (98 unique), `arm_id` (`arm_01`, `arm_02`), `delivery_id`, `assignment_method`, `changed_element`, `held_fixed`, `reported_on`.
8. **`video_segment_metrics.sqlite` -> `video_segment_metrics` (594 rows)**
   - **PK**: `segment_report_id`; **FK**: `delivery_id -> delivery_report.delivery_id`.
   - **Columns**: `segment_report_id`, `delivery_id`, `segment_start_ms`, `segment_end_ms`, `playbacks_at_start`, `playbacks_at_end`, `cta_clicks`, `reported_on`.

---

## 5. Entity Relationships

```mermaid
erDiagram
    MARKETING_REQUESTS ||--|| CAMPAIGN_BRIEFS : "campaign_id"
    MARKETING_REQUESTS ||--o{ CASE_SCOPES : "case_id"
    CAMPAIGN_BRIEFS ||--o{ ADS : "campaign_id"
    CASE_SCOPES ||--o{ DELIVERY_REPORT : "scope_id"
    ADS ||--o{ DELIVERY_REPORT : "ad_id"
    CASE_SCOPES ||--o{ AD_LIMITS : "scope_id"
    ADS ||--o{ AD_LIMITS : "ad_id"
    DELIVERY_REPORT ||--o{ OUTCOME_REPORTS : "delivery_id"
    DELIVERY_REPORT ||--o{ SECONDARY_REPORTS : "delivery_id"
    DELIVERY_REPORT ||--o{ AB_TESTS : "delivery_id"
    DELIVERY_REPORT ||--o{ VIDEO_SEGMENT_METRICS : "delivery_id"
```

---

## 6. Media Inventory

- **Total Assets**: 88 files across 39 brand subdirectories under `dataset/media/` (`amazon`, `amul`, `anker-soundcore`, `apple`, `att`, ..., `stripe`, `target`).
- **Formats**: `60` `.jpg` image stills and `28` `.mp4` videos.
- **Naming Convention**: `media/<brand-slug>/<descriptive-slug>-<numeric-id>.<ext>` (e.g., `media/att/bring-your-phone-still-1448495016928983.jpg`).
- **Linkage**: `ads.media_path` references `media/...` for 213 of 221 rows (8 rows are text-only/empty); 6 `ads.media_path` entries do not resolve to a file on disk.

---

## 7. Important Identifiers & Data Quality Issues

- **Key Identifiers**: `case_id` (request), `campaign_id` (brief & ad catalog), `scope_id` (market/audience/placement & eligibility), `ad_id` (creative variant), `delivery_id` (ad run in a scope on a date), `report_id` (outcome/secondary snapshot), `limit_id` (ad cap/terms), `comparison_id` + `arm_id` (A/B test), `segment_report_id` (video segment).
- **Data Quality & Edge-Case Hazards**:
  1. **Future Leakage**: `outcome_reports`, `secondary_reports`, and `ad_limits` contain rows with `reported_on > as_of` or `effective_on > as_of`.
  2. **Multiple Snapshots per Delivery**: Newer `reported_on <= as_of` rows supersede earlier cumulative snapshots (or mark a cohort pending via `settles_on`).
  3. **Multiple `ad_limits` Rows**: Provisional limits are superseded by later `effective_on <= as_of` rows; `reason` encodes indivisible block quotes, per-ad contribution terms, and test-slot constraints.
  4. **Multi-Delivery Pooling**: Multiple `delivery_report` rows can share `(ad_id, scope_id)` or an `ab_tests` arm.
  5. **Peer Scopes & Missing Media**: 45 `case_scopes` rows have `case_id = NULL` (peer scopes); 6 `ads.media_path` values are missing on disk.

---

## 8. Recommended Data Retrieval Strategy

1. **Strict Cutoff Filtering**: Always filter `delivery_date <= as_of`, `reported_on <= as_of`, and `effective_on <= as_of` before aggregating or ranking.
2. **Latest-Snapshot Deduplication**: Group `outcome_reports` and `secondary_reports` by `delivery_id` and select the latest `reported_on <= as_of`; treat `count IS NULL` or `numerator IS NULL` as `pending`.
3. **Active Limit Resolution**: Group `ad_limits` by `(scope_id, ad_id)` and take the latest `(effective_on, reported_on) <= as_of`, parsing `reason` for indivisible/contribution/test-slot constraints.
4. **Delivery Pooling**: Aggregate `spend_usd`, `outcomes`, `numerator`, and `denominator` across all deliveries sharing `(ad_id, scope_id)` (and per `(comparison_id, arm_id)` for A/B tests).
