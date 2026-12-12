# Marketing Decision AI Agent Architecture (Stage 5)

## 1. Overview & Module Layout

The agent under `code/agent/` integrates Stage 2 (evidence retrieval), Stage 3 (analytics & A/B comparison), and Stage 4 (multimodal creative analysis) into a typed, LangGraph-compatible workflow:

- `code/agent/models.py`: Strict Pydantic v2 output models (`CampaignDecisionOutput`, `AllocationItem`, `DecisionMetricItem`, `CreativeRecommendationItem`, `ComparisonItem`, `EvidenceRefItem`) matching the 8-column `output.csv` contract.
- `code/agent/state.py`: Pydantic `AgentState` tracking request, intent, brief, evidence IDs, performance, creative insights, comparisons, proposed decision, validation errors, revision count, tool-call traces, and token usage.
- `code/agent/llm.py`: Provider-agnostic `LLMProvider` loading credentials from `.env` (`OPENAI_API_KEY`, `GEMINI_API_KEY`) with retry/backoff, structured JSON parsing, and deterministic fallback.
- `code/agent/prompts.py`: System, rationale-synthesis, and validation-revision prompt templates.
- `code/agent/tools.py`: `AgentToolbelt` exposing repository-grounded tools (`get_client_brief`, `retrieve_evidence`, `get_campaign_performance`, `get_ad_performance`, `get_market_performance`, `inspect_creative`, `compare_advertisements`, `calculate_metrics`, `validate_budget_plan`).
- `code/agent/nodes.py` & `code/agent/graph.py`: 10-node `StateGraph` with conditional validation/revision routing.

---

## 2. Workflow Graph & State Transitions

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

---

## 3. Node Responsibilities & Tool Calling

1. **`understand_request`**: Calls `calculate_metrics` to extract primary objective direction, secondary guardrail semantics, and test/creative intent flags.
2. **`retrieve_client_requirements`**: Calls `get_client_brief` to load campaign brief metadata from `dataset/campaign_briefs/`.
3. **`retrieve_relevant_evidence`**: Calls `retrieve_evidence` (`EvidenceRetriever`) enforcing `as_of` cutoffs across all 8 SQLite databases and records `evidence_ids`.
4. **`analyze_campaign_performance`**: Calls `get_campaign_performance` to aggregate deliveries, primary/secondary metrics, and active `ad_limits`.
5. **`inspect_relevant_creatives`**: Calls `inspect_creative` for selective image/video-segment inspection.
6. **`compare_alternatives`**: Calls `compare_advertisements` to analyze completed A/B tests with sample-size and significance checks.
7. **`generate_recommendations`**: Computes optimal, guardrail-compliant allocations via `plan_case`, optionally refines rationale via `LLMProvider`, and validates the result into `CampaignDecisionOutput`.
8. **`validate_decision`**: Calls `validate_budget_plan` to check budget reconciliation, scope eligibility, spend caps, and secondary guardrails.
9. **`revise_decision`**: Conditional fallback node that strips non-compliant allocations and reconciles `unallocated_budget_usd` before re-validating.
10. **`produce_structured_output`**: Serializes `CampaignDecisionOutput.to_csv_row()` into `state.final_output`.

---

## 4. Logging & Credential Safety

Every node appends a `ToolCallTrace` to `state.trace_log` (recording node name, tool name, argument summary, and status) and `TokenUsageSummary` to `state.token_usage`. API keys are read strictly from environment variables via `python-dotenv` and are never written to `trace_log` or output artifacts.
