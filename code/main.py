"""Production batch execution pipeline for the marketing decision AI agent."""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

import pandas as pd

CODE_DIR = Path(__file__).resolve().parent
if str(CODE_DIR) not in sys.path:
    sys.path.insert(0, str(CODE_DIR))

from agent.graph import build_marketing_agent_graph  # noqa: E402
from agent.llm import LLMProvider  # noqa: E402
from agent.state import AgentState  # noqa: E402
from agent.tools import AgentToolbelt  # noqa: E402
from data.csv_loader import load_marketing_requests  # noqa: E402
from services.output_validator import REQUIRED_OUTPUT_COLUMNS, validate_output_csv  # noqa: E402
from tools.creative_tools import VisionAnalyzer  # noqa: E402
from tools.media_utils import CreativeAnalysisCache  # noqa: E402


def _load_checkpoint(checkpoint_path: Path) -> dict[str, dict[str, Any]]:
    completed: dict[str, dict[str, Any]] = {}
    if not checkpoint_path.exists():
        return completed
    with checkpoint_path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            rec = json.loads(line)
            cid = str(rec["row"]["case_id"])
            completed[cid] = rec
    return completed


def run_pipeline(
    dataset_dir: Path,
    requests_csv: Path,
    output_csv: Path,
    checkpoint_path: Path,
    traces_path: Path,
    usage_report_path: Path,
    execution_log_path: Path,
    validation_report_path: Path,
    batch_size: int = 50,
    max_retries: int = 2,
    limit: int | None = None,
    resume: bool = False,
) -> pd.DataFrame:
    """Execute the full agent pipeline with batching, retries, checkpointing, and validation."""
    if batch_size <= 0:
        raise ValueError(f"batch_size must be positive, got {batch_size}")
    if max_retries < 0:
        raise ValueError(f"max_retries must be non-negative, got {max_retries}")

    t0 = time.perf_counter()
    requests = load_marketing_requests(requests_csv)
    if limit is not None:
        requests = requests[:limit]

    completed_map = _load_checkpoint(checkpoint_path) if resume else {}
    if not resume and checkpoint_path.exists():
        checkpoint_path.unlink()

    cache = CreativeAnalysisCache(CODE_DIR / "evaluation" / "creative_cache.json")
    vision = VisionAnalyzer(cache=cache)
    toolbelt = AgentToolbelt(dataset_dir, vision_analyzer=vision)
    llm = LLMProvider()

    failed_cases: list[dict[str, Any]] = []
    stats: dict[str, Any] = {
        "total_requests": len(requests),
        "resumed_from_checkpoint": len(completed_map),
        "processed_now": 0,
        "succeeded": 0,
        "failed": 0,
        "total_retries": 0,
        "validation_failures": 0,
        "model_calls": 0,
        "input_tokens": 0,
        "output_tokens": 0,
        "provider": llm.config.provider,
        "model": llm.config.model,
        "failed_cases": failed_cases,
    }

    try:
        app = build_marketing_agent_graph(toolbelt, llm=llm)
        checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
        pending = [r for r in requests if r.case_id not in completed_map]

        for start in range(0, len(pending), batch_size):
            batch = pending[start : start + batch_size]
            with checkpoint_path.open("a", encoding="utf-8") as ck_file:
                for req in batch:
                    req_dict = req.to_dict()
                    stats["processed_now"] += 1
                    last_err: str | None = None
                    state: AgentState | None = None

                    for attempt in range(max_retries + 1):
                        try:
                            state = app.invoke(AgentState(request=req_dict))
                            if state.final_output is not None and not state.validation_errors:
                                break
                            last_err = "; ".join(state.validation_errors) or "Missing final_output"
                        except Exception as exc:
                            last_err = str(exc)
                        if attempt < max_retries:
                            stats["total_retries"] += 1
                            time.sleep(0.25 * (attempt + 1))

                    if state is not None and state.final_output is not None and not state.validation_errors:
                        stats["succeeded"] += 1
                        stats["model_calls"] += state.token_usage.calls
                        stats["input_tokens"] += state.token_usage.input_tokens
                        stats["output_tokens"] += state.token_usage.output_tokens
                        record = {
                            "row": state.final_output,
                            "trace": {
                                "case_id": req.case_id,
                                "campaign_id": req.campaign_id,
                                "as_of": req.as_of,
                                "objective": req.objective,
                                "steps": [t.model_dump() for t in state.trace_log],
                                "revision_count": state.revision_count,
                                "token_usage": state.token_usage.model_dump(),
                            },
                        }
                        completed_map[req.case_id] = record
                        ck_file.write(json.dumps(record, ensure_ascii=False) + "\n")
                    else:
                        stats["failed"] += 1
                        if state and state.validation_errors:
                            stats["validation_failures"] += 1
                        failed_cases.append({"case_id": req.case_id, "error": last_err})
                        execution_log_path.parent.mkdir(parents=True, exist_ok=True)
                        execution_log_path.write_text(json.dumps(stats, indent=2), encoding="utf-8")
                        raise RuntimeError(f"Case {req.case_id} failed after retries: {last_err}")
    finally:
        toolbelt.close()

    # Preserve exact input order and deduplicate by case_id
    ordered_rows = [completed_map[r.case_id]["row"] for r in requests]
    out_df = pd.DataFrame(ordered_rows, columns=REQUIRED_OUTPUT_COLUMNS)
    output_csv.parent.mkdir(parents=True, exist_ok=True)
    out_df.to_csv(output_csv, index=False)

    traces_path.parent.mkdir(parents=True, exist_ok=True)
    with traces_path.open("w", encoding="utf-8") as tf:
        for r in requests:
            tf.write(json.dumps(completed_map[r.case_id]["trace"], ensure_ascii=False) + "\n")

    elapsed = round(time.perf_counter() - t0, 2)
    stats["duration_seconds"] = elapsed
    stats["succeeded"] = len(ordered_rows)

    execution_log_path.parent.mkdir(parents=True, exist_ok=True)
    execution_log_path.write_text(json.dumps(stats, indent=2), encoding="utf-8")

    n_reqs = len(out_df)
    total_tok = stats["input_tokens"] + stats["output_tokens"]
    avg_tok = round(total_tok / n_reqs, 2) if n_reqs else 0
    usage_md = f"""# Token Usage and Cost Report

- **Requests Processed**: {n_reqs}
- **Execution Mode**: LangGraph-compatible Agent Pipeline (`{stats['provider']}`)
- **Model Providers / Names**: `{stats['provider']}` / `{stats['model']}`
- **Total Model Calls**: {stats['model_calls']}
- **Input Tokens**: {stats['input_tokens']}
- **Output Tokens**: {stats['output_tokens']}
- **Total Tokens**: {total_tok}
- **Average Tokens per Request**: {avg_tok}
- **Estimated Total Cost (USD)**: $0.00
- **Estimated Cost per Request (USD)**: $0.00
- **Wall-Clock Runtime**: {elapsed:.2f}s
"""
    usage_report_path.parent.mkdir(parents=True, exist_ok=True)
    usage_report_path.write_text(usage_md, encoding="utf-8")

    if limit is None:
        validate_output_csv(
            dataset_dir=dataset_dir,
            requests_csv=requests_csv,
            output_csv=output_csv,
            report_md=validation_report_path,
        )

    return out_df


def main() -> None:
    repo_root = CODE_DIR.parent
    eval_dir = CODE_DIR / "evaluation"
    parser = argparse.ArgumentParser(description="Run full campaign planning pipeline.")
    parser.add_argument("--dataset-dir", type=Path, default=repo_root / "dataset")
    parser.add_argument("--input", type=Path, default=repo_root / "dataset" / "marketing_requests.csv")
    parser.add_argument("--output", type=Path, default=repo_root / "output.csv")
    parser.add_argument("--checkpoint", type=Path, default=eval_dir / "checkpoint.jsonl")
    parser.add_argument("--traces", type=Path, default=eval_dir / "traces.jsonl")
    parser.add_argument("--usage-report", type=Path, default=eval_dir / "usage_report.md")
    parser.add_argument("--execution-log", type=Path, default=eval_dir / "execution_log.json")
    parser.add_argument("--validation-report", type=Path, default=eval_dir / "output_validation_report.md")
    parser.add_argument("--batch-size", type=int, default=50)
    parser.add_argument("--max-retries", type=int, default=2)
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()

    out_df = run_pipeline(
        dataset_dir=args.dataset_dir,
        requests_csv=args.input,
        output_csv=args.output,
        checkpoint_path=args.checkpoint,
        traces_path=args.traces,
        usage_report_path=args.usage_report,
        execution_log_path=args.execution_log,
        validation_report_path=args.validation_report,
        batch_size=args.batch_size,
        max_retries=args.max_retries,
        limit=args.limit,
        resume=args.resume,
    )
    print(f"Generated {len(out_df)} plans -> {args.output}")


if __name__ == "__main__":
    main()
