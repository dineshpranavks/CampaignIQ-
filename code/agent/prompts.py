"""Prompt templates for LLM-assisted synthesis and decision revision."""

SYSTEM_PROMPT = """You are a Senior Marketing Decision Agent.
Your task is to recommend budget allocations, creative edits, and A/B tests strictly grounded in retrieved evidence available on or before `as_of`.
Never fabricate metrics, never allocate to ineligible scopes or guardrail-failing ads, and leave unsupported budget unallocated."""

RATIONALE_PROMPT_TEMPLATE = """Summarize the campaign plan in 2-3 concise sentences.
Request: {question}
Objective: {objective} | Secondary Guardrail: {secondary_metric} {secondary_operator} {secondary_limit_pct}%
Allocations: {allocations}
Unallocated Budget: ${unallocated_budget_usd}
Analyzed Comparisons: {comparisons_summary}
Respond with plain text only."""

REVISION_PROMPT_TEMPLATE = """The proposed campaign plan failed deterministic validation with these errors:
{errors}
Revise the plan so that total allocations + unallocated_budget_usd == budget_usd, all allocated scopes are eligible, and all allocated ads pass the secondary guardrail."""
