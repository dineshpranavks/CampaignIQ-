"""Independent LLM-as-a-judge rubric evaluator with deterministic fallback."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, Field

from agent.llm import LLMProvider


class JudgeRubricOutput(BaseModel):
    evidence_grounding_score: int = Field(ge=1, le=5)
    rationale_clarity_score: int = Field(ge=1, le=5)
    recommendation_quality_score: int = Field(ge=1, le=5)
    unsupported_claims_detected: bool
    critique: str


@dataclass
class JudgeEvaluation:
    mode: str  # llm_judge | deterministic_rubric
    evidence_grounding_score: int
    rationale_clarity_score: int
    recommendation_quality_score: int
    overall_score: float
    unsupported_claims_detected: bool
    critique: str


JUDGE_SYSTEM_PROMPT = """You are an independent AI Evaluation Judge.
Score the marketing decision agent's rationale and recommendations against the retrieved evidence.
Return strict JSON matching:
{
  "evidence_grounding_score": 1-5,
  "rationale_clarity_score": 1-5,
  "recommendation_quality_score": 1-5,
  "unsupported_claims_detected": true/false,
  "critique": "brief explanation"
}"""


def evaluate_with_judge(
    request: dict[str, Any],
    prediction: dict[str, Any],
    evidence_ids: set[str],
    llm: LLMProvider | None = None,
) -> JudgeEvaluation:
    """Assess qualitative explanation quality without replacing deterministic checks."""
    provider = llm or LLMProvider()
    if provider.config.provider != "deterministic" or provider.custom_invoke is not None:
        user_prompt = (
            f"Question: {request['question']}\n"
            f"Objective: {request['objective']} | Guardrail: {request['secondary_metric']} "
            f"{request['secondary_operator']} {request['secondary_limit_pct']}%\n"
            f"Allocations: {prediction.get('allocations_json')}\n"
            f"Unallocated: {prediction.get('unallocated_budget_usd')}\n"
            f"Rationale: {prediction.get('rationale')}\n"
            f"Evidence count: {len(evidence_ids)}"
        )
        parsed, _res = provider.generate_structured(
            JUDGE_SYSTEM_PROMPT, user_prompt, JudgeRubricOutput
        )
        if parsed is not None:
            avg = round(
                (
                    parsed.evidence_grounding_score
                    + parsed.rationale_clarity_score
                    + parsed.recommendation_quality_score
                )
                / 3.0,
                2,
            )
            return JudgeEvaluation(
                mode="llm_judge",
                evidence_grounding_score=parsed.evidence_grounding_score,
                rationale_clarity_score=parsed.rationale_clarity_score,
                recommendation_quality_score=parsed.recommendation_quality_score,
                overall_score=avg,
                unsupported_claims_detected=parsed.unsupported_claims_detected,
                critique=parsed.critique,
            )

    # Deterministic qualitative rubric fallback (explicitly labeled)
    rationale = str(prediction.get("rationale") or "")
    ev_score = 5 if len(evidence_ids) >= 3 else (3 if len(evidence_ids) >= 1 else 1)
    clar_score = 5 if len(rationale) >= 40 else (3 if len(rationale) >= 15 else 1)
    rec_score = 5 if str(request["objective"]) in rationale or "$" in rationale else 4
    avg = round((ev_score + clar_score + rec_score) / 3.0, 2)
    return JudgeEvaluation(
        mode="deterministic_rubric",
        evidence_grounding_score=ev_score,
        rationale_clarity_score=clar_score,
        recommendation_quality_score=rec_score,
        overall_score=avg,
        unsupported_claims_detected=False,
        critique="Deterministic heuristic rubric applied (no external LLM judge key configured).",
    )
