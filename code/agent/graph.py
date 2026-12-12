"""LangGraph-compatible state-graph workflow for the marketing decision agent."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from agent.llm import LLMProvider
from agent.nodes import AgentNodes
from agent.state import AgentState
from agent.tools import AgentToolbelt

END = "__END__"


class CompiledStateGraph:
    """Executable state graph supporting linear and conditional edges."""

    def __init__(
        self,
        nodes: dict[str, Callable[[AgentState], AgentState]],
        edges: dict[str, str],
        conditional_edges: dict[str, tuple[Callable[[AgentState], str], dict[str, str]]],
        entry_point: str,
    ):
        self.nodes = nodes
        self.edges = edges
        self.conditional_edges = conditional_edges
        self.entry_point = entry_point

    def invoke(self, initial_state: AgentState) -> AgentState:
        state = initial_state
        current = self.entry_point
        steps = 0
        while current != END:
            if steps > 30:
                state.errors.append("Workflow exceeded maximum step limit.")
                break
            fn = self.nodes[current]
            state = fn(state)
            steps += 1
            if current in self.conditional_edges:
                router, mapping = self.conditional_edges[current]
                route_key = router(state)
                current = mapping.get(route_key, END)
            else:
                current = self.edges.get(current, END)
        return state


class StateGraph:
    """Minimal LangGraph-compatible StateGraph builder."""

    def __init__(self, _state_type: type[AgentState]):
        self._nodes: dict[str, Callable[[AgentState], AgentState]] = {}
        self._edges: dict[str, str] = {}
        self._cond_edges: dict[str, tuple[Callable[[AgentState], str], dict[str, str]]] = {}
        self._entry: str = ""

    def add_node(self, name: str, fn: Callable[[AgentState], AgentState]) -> None:
        self._nodes[name] = fn

    def set_entry_point(self, name: str) -> None:
        self._entry = name

    def add_edge(self, src: str, dst: str) -> None:
        self._edges[src] = dst

    def add_conditional_edges(
        self, src: str, router: Callable[[AgentState], str], mapping: dict[str, str]
    ) -> None:
        self._cond_edges[src] = (router, mapping)

    def compile(self) -> CompiledStateGraph:
        return CompiledStateGraph(
            self._nodes, self._edges, self._cond_edges, self._entry
        )


def _validation_router(state: AgentState) -> str:
    if state.validation_errors and state.revision_count < state.max_revisions:
        return "revise"
    return "finalize"


def build_marketing_agent_graph(
    toolbelt: AgentToolbelt, llm: LLMProvider | None = None
) -> CompiledStateGraph:
    """Construct and compile the 10-node marketing decision workflow."""
    nodes = AgentNodes(toolbelt, llm or LLMProvider())
    graph = StateGraph(AgentState)

    graph.add_node("understand_request", nodes.understand_request)
    graph.add_node("retrieve_client_requirements", nodes.retrieve_client_requirements)
    graph.add_node("retrieve_relevant_evidence", nodes.retrieve_relevant_evidence)
    graph.add_node("analyze_campaign_performance", nodes.analyze_campaign_performance)
    graph.add_node("inspect_relevant_creatives", nodes.inspect_relevant_creatives)
    graph.add_node("compare_alternatives", nodes.compare_alternatives)
    graph.add_node("generate_recommendations", nodes.generate_recommendations)
    graph.add_node("validate_decision", nodes.validate_decision)
    graph.add_node("revise_decision", nodes.revise_decision)
    graph.add_node("produce_structured_output", nodes.produce_structured_output)

    graph.set_entry_point("understand_request")
    graph.add_edge("understand_request", "retrieve_client_requirements")
    graph.add_edge("retrieve_client_requirements", "retrieve_relevant_evidence")
    graph.add_edge("retrieve_relevant_evidence", "analyze_campaign_performance")
    graph.add_edge("analyze_campaign_performance", "inspect_relevant_creatives")
    graph.add_edge("inspect_relevant_creatives", "compare_alternatives")
    graph.add_edge("compare_alternatives", "generate_recommendations")
    graph.add_edge("generate_recommendations", "validate_decision")
    graph.add_conditional_edges(
        "validate_decision",
        _validation_router,
        {"revise": "revise_decision", "finalize": "produce_structured_output"},
    )
    graph.add_edge("revise_decision", "validate_decision")
    graph.add_edge("produce_structured_output", END)

    return graph.compile()


def run_agent_on_request(
    request: dict[str, Any], dataset_dir: str | Path, llm: LLMProvider | None = None
) -> AgentState:
    """Execute the full agent graph on a single marketing request."""
    toolbelt = AgentToolbelt(dataset_dir)
    try:
        app = build_marketing_agent_graph(toolbelt, llm=llm)
        return app.invoke(AgentState(request=request))
    finally:
        toolbelt.close()
