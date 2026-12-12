# AI Interview Preparation Guide

## Architecture
- **Why did we use LangGraph?**
  A typed `StateGraph` makes multi-step tool orchestration explicit, inspectable, and deterministic. Its conditional edges cleanly model the `validate_decision <-> revise_decision` feedback loop without ad-hoc `while` loops.
- **Why use one orchestrator instead of multiple agents?**
  Each request is a single bounded decision over ~2–4 scopes and ~4–10 ads. One orchestrator with specialized tools avoids inter-agent message overhead, keeps shared state consistent, and simplifies tracing and latency control.
- **How does agent state work?**
  `AgentState` (Pydantic v2) carries the request, parsed intent, brief metadata, `evidence_ids`, performance metrics, creative insights, comparisons, `CampaignDecisionOutput`, `validation_errors`, `revision_count`, `trace_log`, and `token_usage`.
- **How are tools registered and executed?**
  `AgentToolbelt` wraps `EvidenceRetriever`, `DatasetStore`, `services.*`, and `tools.creative_tools`. Nodes invoke typed methods on `AgentToolbelt` and log every call to `state.trace_log`.

## LLM Engineering
- **How does tool calling work?**
  Deterministic nodes invoke repository-backed Python tools (`get_client_brief`, `retrieve_evidence`, `get_campaign_performance`, `inspect_creative`, `compare_advertisements`, `validate_budget_plan`) so all numbers and IDs come from SQLite, never LLM memory.
- **How is structured output generated?**
  `CampaignDecisionOutput` (Pydantic v2) validates every field (`allocations`, `decision_metrics`, `creative_recommendations`, `comparisons`, `evidence_refs`, `rationale`) and serializes via `.to_csv_row()`.
- **How are hallucinations controlled?**
  All math, allocations, and metric statuses are computed deterministically by `services/` and `planner.py`, then independently verified by `validate_decision_plan` before output.
- **How are models selected?**
  `LLMProvider` reads `LLM_PROVIDER` and `VISION_MODEL` from `.env`, defaulting to `deterministic` when no API key is configured.

## Data Engineering
- **How do SQLite databases connect?**
  `DatabaseManager` opens cached, read-only (`?mode=ro`) `sqlite3` connections across all 8 `.sqlite` files and executes parameterized queries (`?` placeholders).
- **How is evidence retrieved?**
  `EvidenceRetriever.retrieve(req)` joins `case_id -> case_scopes -> delivery_report -> outcome_reports / secondary_reports / ab_tests / video_segment_metrics` and `ad_limits` + `ads` + `campaign_briefs`.
- **How do we prevent future-data leakage?**
  Every query filters `delivery_date <= as_of`, `reported_on <= as_of`, and `effective_on <= as_of`, taking the latest snapshot per `delivery_id` / `(scope_id, ad_id)` so signed reviews supersede provisional ones without leaking future dates.

## Multimodal AI
- **How are advertisements inspected?**
  `build_creative_metadata` extracts copy/CTA/media status; `analyze_case_creatives` selectively inspects only ads active in the case's deliveries/segments.
- **How are images and videos processed?**
  Images are validated for path safety, resized to `max_image_dim=768` via Pillow, and JPEG-encoded. Videos are analyzed via `video_segment_metrics` (`MM:SS–MM:SS` retention and CTA click rate), extracting at most one keyframe when `ffmpeg` is available.
- **How do we control inference costs?**
  Selective inspection (active ads only), image downscaling, content-addressed SHA-256 caching (`CreativeAnalysisCache`), and deterministic fallback when no API key is set.

## Marketing Analytics
- **How are campaign metrics calculated?**
  `services/metrics.py` pools deliveries per `(ad_id, scope_id)` and computes CTR, CPC, CVR, `cost_per_outcome`, `net_value`, and `secondary_rate` with `unavailable` for zero denominators and `pending` for unsettled `settles_on` reports.
- **How do we compare advertisements?**
  `compare_ads` checks matching `country`, `region`, `platform`, `channel`, `audience`, and `window_days`, requiring settled metrics and guardrail compliance before declaring a winner.
- **How are A/B tests evaluated?**
  `analyze_ab_test` pools arm deliveries, computes 95% Wilson CIs, and runs a two-proportion z-test only when both arms are settled with `denominator >= 20`, otherwise reporting `insufficient_evidence`.

## Optimization
- **How do we allocate budget?**
  Divisible capped scopes use greedy marginal-efficiency ranking (`outcomes / spend_usd`, optimal for separable linear caps); indivisible/contribution-quoted blocks use discrete single-block selection.
- **How are constraints enforced?**
  Pre-filtering removes ineligible scopes, zero caps, pending/unavailable reports, failing guardrails, and non-positive `net_value`; `validate_decision_plan` independently re-verifies every constraint.
- **Why might budget remain unallocated?**
  When scope/ad caps are exhausted, remaining options fail the secondary guardrail, outcomes/secondary metrics are pending, or `net_value <= 0`.

## Evaluation
- **How do we measure agent quality?**
  `code/evaluation/main.py` measures schema pass rate, metric calculation accuracy, budget/guardrail/unsupported-claim violation rates, evidence precision/recall vs `sample_output.csv`, and qualitative judge scores (`judge.py`).
- **What is deterministic evaluation?**
  Recomputing ground-truth metrics from SQLite at `as_of` and verifying budget, cap, eligibility, guardrail, and schema rules mathematically.
- **What is LLM-as-a-judge?**
  An independent structured rubric (`JudgeRubricOutput`) scoring explanation clarity, grounding, and recommendation quality (1–5) without overriding deterministic checks.
- **How do we debug failed decisions?**
  Every failure is attributed to `schema`, `evidence_retrieval`, `analytics`, `constraints`, or `decision` with the offending ID and suggested fix in `evaluation.md` and `evaluation_results.json`.

## Engineering Trade-offs
- **Major challenges**: Multiple snapshots per `delivery_id`, `effective_on > as_of` in `ad_limits`, structured rules embedded in `ad_limits.reason` (indivisible blocks, contribution terms, test slots), and missing media files on disk.
- **Alternatives considered**: Using an external MILP solver (unnecessary for separable caps and single-block selection) or running an LLM on every math step (risks arithmetic hallucinations).
- **Current limitations**: Keyframe extraction requires `ffmpeg`; 6 `media_path` entries are missing on disk; qualitative judge falls back to deterministic heuristics without an API key.
- **How to scale**: Partition requests across worker processes sharing a read-only SQLite/Parquet cache and Redis/SQLite-backed `CreativeAnalysisCache` with async rate-limited LLM batching.
