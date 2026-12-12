"""Pydantic-validated state definition for the marketing decision agent graph."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from agent.models import CampaignDecisionOutput


class ToolCallTrace(BaseModel):
    node: str
    tool_name: str
    args_summary: str
    status: str


class TokenUsageSummary(BaseModel):
    provider: str = "deterministic"
    model: str = "none"
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0


class AgentState(BaseModel):
    """Typed, validated state passed across all LangGraph workflow nodes."""

    request: dict[str, Any]
    parsed_intent: dict[str, Any] = Field(default_factory=dict)
    client_brief: dict[str, Any] = Field(default_factory=dict)
    evidence_summary: dict[str, Any] = Field(default_factory=dict)
    evidence_ids: list[str] = Field(default_factory=list)
    performance_analysis: list[dict[str, Any]] = Field(default_factory=list)
    creative_analysis: dict[str, Any] = Field(default_factory=dict)
    comparisons: list[dict[str, Any]] = Field(default_factory=list)
    proposed_decision: CampaignDecisionOutput | None = None
    validation_errors: list[str] = Field(default_factory=list)
    revision_count: int = 0
    max_revisions: int = 2
    trace_log: list[ToolCallTrace] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    token_usage: TokenUsageSummary = Field(default_factory=TokenUsageSummary)
    final_output: dict[str, Any] | None = None
