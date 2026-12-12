# Production Execution Pipeline & Output Validation (Stage 8)

## 1. Pipeline Architecture

- `code/main.py`: Production batch runner executing the full LangGraph-compatible agent (`build_marketing_agent_graph`) over `dataset/marketing_requests.csv`.
- `code/services/output_validator.py`: Independent `output.csv` validator (`validate_output_csv`) verifying exact 8-column header, 500-row 1-to-1 `case_id` coverage, JSON array validity, Pydantic `CampaignDecisionOutput` schema, budget reconciliation, scope/ad caps, eligibility, guardrails, and evidence references.

---

## 2. How to Run the Entire Pipeline

From the repository root (`hackerrank-orchestrate-december26/`):

```bash
python code/main.py
```

Key options:
- `--batch-size 50`: Number of requests per checkpointed batch.
- `--max-retries 2`: Retry budget per request on transient errors.
- `--limit N`: Process only the first `N` requests for smoke testing.
- `--resume`: Resume an interrupted run from `code/evaluation/checkpoint.jsonl`, skipping already completed `case_id`s.

---

## 3. Resuming an Interrupted Run

If execution stops mid-run (e.g., network/API interruption), rerun with `--resume`:

```bash
python code/main.py --resume
```

`code/main.py` loads `code/evaluation/checkpoint.jsonl`, skips any `case_id` already checkpointed, processes only remaining requests, and reconstructs `output.csv` in the exact input order without duplicate rows.

---

## 4. Validating Generated Predictions

1. **Automatic Validation**: Full runs (`--limit` unset) automatically run `validate_output_csv` and write `code/evaluation/output_validation_report.md`.
2. **Independent Evaluation**: Run the Stage 7 evaluator over `output.csv`:

```bash
python code/evaluation/main.py --mode csv
```

This produces `code/evaluation/evaluation.md` and `code/evaluation/evaluation_results.json`.

---

## 5. Observability Artifacts

- `output.csv`: Final 500 scored campaign plans.
- `code/evaluation/traces.jsonl`: Per-case agent node and tool-call execution traces.
- `code/evaluation/execution_log.json`: Counts of total, succeeded, failed, retried, and validation-failed requests plus runtime.
- `code/evaluation/usage_report.md`: Model calls, token counts, and estimated cost report.
- `code/evaluation/output_validation_report.md`: Independent structural and constraint validation report.
