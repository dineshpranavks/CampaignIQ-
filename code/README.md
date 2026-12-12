# Are the Campaigns Working? — Marketing Decision AI Agent

## 1. Problem Statement
Across **30 client campaigns** and **500 scored requests**, decide which ad variants to fund, where to run them, and how to split each client's remaining budget while respecting `as_of` reporting cutoffs, scope/ad limits, secondary guardrails, completed A/B comparisons, and multimodal creative evidence.

---

## 2. Solution Architecture & Tech Stack
- **Language & Core Libraries**: Python 3.12, `pandas`, `sqlite3`, `pydantic` v2, `python-dotenv`, `Pillow`, `openai` (optional).
- **Data Layer (`code/data/`)**: Read-only CSV loader (`csv_loader.py`), cached read-only SQLite connection manager (`db.py`), entity repositories (`repositories.py`), integrity validator (`validator.py`), and unified `EvidenceRetriever` (`evidence.py`).
- **Analytics & Optimization (`code/services/`)**: Funnel/primary/secondary metrics & Wilson 95% CIs (`metrics.py`), condition-aware comparisons & A/B z-tests (`comparison.py`), deterministic risk-aware budget allocator (`allocation.py`), independent plan validator (`validation.py`), and `output.csv` validator (`output_validator.py`).
- **Multimodal Creative Tools (`code/tools/`)**: Media validation/resizing/SHA-256 caching (`media_utils.py`), creative/video-segment analyzer (`creative_tools.py`), and fast dataset store (`dataset_tools.py`).
- **Decision Agent (`code/agent/`)**: LangGraph-compatible 10-node `StateGraph` (`graph.py`, `nodes.py`, `state.py`, `models.py`, `llm.py`, `prompts.py`, `tools.py`) with a conditional `validate_decision <-> revise_decision` loop.
- **Evaluation (`code/evaluation/`)**: End-to-end evaluator (`main.py`) + structured rubric judge (`judge.py`).

---

## 3. Agent Workflow & Tool Calling
1. `understand_request` (`calculate_metrics`) -> parses objective, guardrail, and test/creative intent.
2. `retrieve_client_requirements` (`get_client_brief`) -> loads `dataset/campaign_briefs/*.md`.
3. `retrieve_relevant_evidence` (`retrieve_evidence`) -> queries all 8 SQLite DBs with `reported_on <= as_of` and `effective_on <= as_of`.
4. `analyze_campaign_performance` (`get_campaign_performance`) -> pools multi-delivery `(ad_id, scope_id)` metrics.
5. `inspect_relevant_creatives` (`inspect_creative`) -> selectively inspects active creative assets and `video_segment_metrics`.
6. `compare_alternatives` (`compare_advertisements`) -> evaluates completed `ab_tests` at cutoff.
7. `generate_recommendations` (`plan_case`) -> computes optimal guardrail-compliant allocations and builds `CampaignDecisionOutput`.
8. `validate_decision` (`validate_budget_plan`) -> conditionally routes to `revise_decision` (up to 2 retries) or `produce_structured_output`.

---

## 4. Multimodal Processing & Budget Allocation Methodology
- **Multimodal**: Only active campaign/peer creatives are inspected; images are resized (`max_image_dim=768`) and cached by `(model_name, sha256)`; videos use `video_segment_metrics` (`MM:SS–MM:SS`) with optional single-frame extraction.
- **Optimization**: Divisible capped scopes use optimal greedy marginal-efficiency ranking (`outcomes / spend_usd`); indivisible/contribution-quoted blocks use discrete single-block selection. Unsupported, pending, or guardrail-failing spend stays in `unallocated_budget_usd`.

---

## 5. Reproducibility & Running Instructions
- **Python**: `3.12+`
- **Install**:
  ```bash
  pip install -r code/requirements.txt
  ```
- **Environment Variables** (optional, via `.env` at repo root): `OPENAI_API_KEY`, `GEMINI_API_KEY`, `VISION_MODEL`, `LLM_PROVIDER` (defaults to `deterministic`).
- **Run Full 500-Request Pipeline** (generates `output.csv` at repo root):
  ```bash
  python code/main.py
  ```
- **Resume Interrupted Run**:
  ```bash
  python code/main.py --resume
  ```
- **Run Evaluator & Unit Tests**:
  ```bash
  python code/evaluation/main.py --mode csv
  python -m unittest discover -s code/tests -v
  ```

---

## 6. Submission Artifacts & Known Limitations
- **Artifacts**: `code.zip`, `output.csv`, `chat_transcript.zip`.
- **Reproducibility**: Default execution is 100% deterministic (`0` external LLM calls, `$0.00` API cost).
- **Known Limitations**: Video keyframe extraction requires `ffmpeg` on `PATH`; `6` `ads.media_path` entries in the dataset do not exist on disk and are flagged as `unavailable`; without an external LLM key, qualitative rationale/judge steps use deterministic templates/heuristics.
