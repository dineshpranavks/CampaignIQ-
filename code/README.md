# Are the Campaigns Working? — Marketing Decision AI Agent

An end-to-end, cutoff-safe, deterministic-first **LangGraph-compatible Marketing Decision AI Agent** and **Evaluation Framework** for the HackerRank Orchestrate December 2026 Challenge.

---

## 1. Problem Statement

Across **30 client campaigns** and **500 scored requests**, the agent must decide which ad variants to fund, where to run them, and how to split each client's remaining budget while:
- Enforcing strict `as_of` reporting cutoffs (`delivery_date <= as_of`, `reported_on <= as_of`, `effective_on <= as_of`).
- Respecting market/placement eligibility, scope spend caps, and active ad limits (including indivisible block quotes, per-order contribution terms, and test-slot constraints).
- Protecting each client's secondary metric guardrail (`<=` or `>=` threshold) and leaving unsupported budget unallocated.
- Analyzing completed A/B comparisons, video segment engagement, and creative assets, and proposing controlled follow-up tests with cost and deadline feasibility.

---

## 2. Solution Architecture & Directory Layout

```text
code/
├── main.py                      # Batch execution pipeline (checkpointing, retries, resume)
├── planner.py                   # Deterministic constraint parser, optimizer & test/creative planner
├── requirements.txt             # Python dependencies
├── agent/                       # LangGraph-compatible 10-node StateGraph & Pydantic models
│   ├── graph.py                 # StateGraph, conditional routing, run_agent_on_request
│   ├── nodes.py                 # 10 workflow nodes (understand -> retrieve -> analyze -> validate/revise)
│   ├── state.py                 # Typed Pydantic AgentState, ToolCallTrace, TokenUsageSummary
│   ├── models.py                # Strict Pydantic v2 output contract (CampaignDecisionOutput)
│   ├── llm.py                   # Provider-agnostic LLMProvider (OpenAI / Gemini / deterministic)
│   ├── prompts.py               # System, rationale, and revision prompt templates
│   └── tools.py                 # AgentToolbelt exposing repository-backed tools
├── data/                        # Read-only CSV & SQLite ingestion + temporal validation
│   ├── csv_loader.py            # Validated marketing_requests.csv loader
│   ├── db.py                    # Cached read-only (?mode=ro) SQLite connection manager
│   ├── repositories.py          # Entity repositories with as_of cutoff & snapshot resolution
│   ├── validator.py             # Identifier, FK, timestamp, and numeric validation
│   └── evidence.py              # Unified EvidenceRetriever & CaseEvidence bundle
├── services/                    # Analytics, A/B stats, optimization & validation engines
│   ├── metrics.py               # Funnel/primary/secondary metrics, Wilson 95% CIs, trends
│   ├── comparison.py            # Condition-aware ad comparisons & two-proportion z-tests
│   ├── allocation.py            # Risk-aware greedy & discrete single-block budget optimizer
│   ├── validation.py            # Independent constraint & guardrail validator
│   └── output_validator.py      # Independent output.csv schema & constraint validator
├── tools/                       # Multimodal creative inspection & dataset utilities
│   ├── dataset_tools.py         # Fast in-memory DatasetStore & structured ad_limits parser
│   ├── media_utils.py           # Path-safe media check, Pillow resizing, ffmpeg keyframe, SHA-256 cache
│   └── creative_tools.py        # VisionAnalyzer, video segment analyzer, causal-safe comparison
├── evaluation/                  # Independent evaluation framework & run reports
│   ├── main.py                  # Full agent (--mode agent) & CSV (--mode csv) evaluator
│   ├── judge.py                 # Structured LLM-as-a-judge rubric with deterministic fallback
│   ├── evaluation.md            # Per-case verdicts (500/500 PASS)
│   ├── evaluation_results.json  # Machine-readable evaluation metrics
│   ├── output_validation_report.md # Independent output.csv validation summary
│   ├── usage_report.md          # Token usage & cost report
│   ├── execution_log.json       # Batch execution telemetry
│   └── traces.jsonl             # Per-case agent execution traces
├── docs/                        # Stage-by-stage technical documentation & interview prep
└── tests/                       # 34 unit & integration tests across Stages 2–7
```

---

## 3. Agent Workflow & Tool Calling

```mermaid
flowchart TD
    A["understand_request"] --> B["retrieve_client_requirements"]
    B --> C["retrieve_relevant_evidence"]
    C --> D["analyze_campaign_performance"]
    D --> E["inspect_relevant_creatives"]
    E --> F["compare_alternatives"]
    F --> G["generate_recommendations"]
    G --> H["validate_decision"]
    H -->|"errors & revision_count < 2"| I["revise_decision"]
    I --> H
    H -->|"valid or max revisions"| J["produce_structured_output"]
```

- **Grounded Tooling**: `AgentToolbelt` exposes `get_client_brief`, `retrieve_evidence`, `get_campaign_performance`, `get_ad_performance`, `get_market_performance`, `inspect_creative`, `compare_advertisements`, `calculate_metrics`, and `validate_budget_plan`.
- **Anti-Hallucination Design**: All metrics, statuses (`confirmed`, `pending`, `unavailable`, `projected`), and dollar allocations are computed deterministically from SQLite and validated against `CampaignDecisionOutput` and `validate_decision_plan`.

---

## 4. Multimodal Processing & Budget Optimization

- **Multimodal Creative Inspection**: Only active campaign/peer creatives are inspected. Images are resized (`max_image_dim=768`) and cached by `(model_name, sha256)`; videos use `video_segment_metrics` (`MM:SS–MM:SS` retention and CTA click rate) with optional single-frame extraction via `ffmpeg`.
- **Budget Optimization**:
  - *Divisible capped scopes*: Optimal greedy marginal-efficiency ranking (`outcomes / spend_usd`) subject to scope and active ad caps.
  - *Indivisible / contribution-quoted blocks*: Exact discrete single-block selection (`floor(quoted_budget * outcomes / spend)`).
  - *Risk-aware unallocation*: Pending cohorts, failing guardrails, zero outcomes, and non-positive `net_value` are excluded, leaving unsupported dollars in `unallocated_budget_usd`.

---

## 5. Setup & Reproduction

### Prerequisites
- Python **3.12+**

### Installation
```bash
pip install -r code/requirements.txt
```

### Environment Variables (Optional)
Create `.env` at the repository root (never commit or include in `code.zip`):
```env
OPENAI_API_KEY=
GEMINI_API_KEY=
LLM_PROVIDER=deterministic
VISION_MODEL=gpt-4o-mini
```

### Run Commands (from repository root)
```bash
# 1. Generate output.csv (500 scored requests) + traces + usage_report.md
python code/main.py

# 2. Resume an interrupted run from checkpoint
python code/main.py --resume

# 3. Evaluate output.csv (writes evaluation/evaluation.md & evaluation_results.json)
python code/evaluation/main.py --mode csv

# 4. Run full end-to-end agent evaluation on the 37 worked samples
python code/evaluation/main.py --mode agent --requests dataset/sample_marketing_requests.csv --ground-truth dataset/sample_output.csv

# 5. Run all 34 unit & integration tests
python -m unittest discover -s code/tests -v
```

---

## 6. Verified Results & Known Limitations

- **Sample Benchmark (37 cases)**: **37/37 PASS** (`100.0%` allocation exact match, `1.0` metric accuracy, `0.0%` budget/guardrail violations).
- **Scored Run (500 cases)**: **500/500 PASS** in `evaluation/evaluation.md`; `output.csv` independently validated (`500/500` rows, `0` schema/constraint errors); `0` external LLM calls (`$0.00` API cost).
- **Known Limitations**:
  - Video keyframe extraction requires `ffmpeg` on `PATH`.
  - `6` `ads.media_path` records in `ads.sqlite` do not exist on disk and are flagged as `unavailable`.
  - Without an API key in `.env`, rationale refinement and judge scoring use deterministic templates/heuristics.
