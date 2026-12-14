import os
import threading

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command

from src.graph_nodes import (
    deterministic_gate_node,
    human_approval_node,
    make_paper_execute_node,
    make_research_and_propose_node,
    no_action_node,
    prepare_context_node,
    rejected_terminal_node,
)
from src.llm import LLMClient
from src.schemas import FundState

_CYCLE_LOCKS_GUARD = threading.Lock()
_CYCLE_LOCKS: dict[tuple[str, str], threading.Lock] = {}


def _get_cycle_lock(db_path: str, thread_id: str) -> threading.Lock:
    normalized_db = ":memory:" if db_path == ":memory:" else os.path.realpath(db_path)
    key = (normalized_db, thread_id)
    with _CYCLE_LOCKS_GUARD:
        lock = _CYCLE_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _CYCLE_LOCKS[key] = lock
        return lock


def _route_after_prepare(state: FundState) -> str:
    if state.get("route") == "no_action":
        return "no_action"
    return "research_and_propose"


def _route_after_research(state: FundState) -> str:
    if state.get("route") == "no_action" or state.get("proposal") is None:
        return "no_action"
    return "deterministic_gate"


def _route_after_gate(state: FundState) -> str:
    route = state.get("route")
    if route == "awaiting_human_approval":
        return "human_approval"
    if route in {"risk_rejected", "compliance_rejected", "revise"}:
        return "rejected_terminal"
    return "no_action"


def _route_after_human(state: FundState) -> str:
    if state.get("route") == "paper_execute" and state.get("human_approved") is True:
        return "paper_execute"
    return "rejected_terminal"


def build_minimal_graph(checkpointer, llm_client: LLMClient):
    """Build and compile the Phase 1 minimal vertical slice StateGraph(FundState)."""
    builder = StateGraph(FundState)
    builder.add_node("prepare_context", prepare_context_node)
    builder.add_node("research_and_propose", make_research_and_propose_node(llm_client))
    builder.add_node("deterministic_gate", deterministic_gate_node)
    builder.add_node("human_approval", human_approval_node)
    builder.add_node("paper_execute", make_paper_execute_node(checkpointer))
    builder.add_node("no_action", no_action_node)
    builder.add_node("rejected_terminal", rejected_terminal_node)

    builder.add_edge(START, "prepare_context")
    builder.add_conditional_edges(
        "prepare_context",
        _route_after_prepare,
        {
            "no_action": "no_action",
            "research_and_propose": "research_and_propose",
        },
    )
    builder.add_conditional_edges(
        "research_and_propose",
        _route_after_research,
        {
            "no_action": "no_action",
            "deterministic_gate": "deterministic_gate",
        },
    )
    builder.add_conditional_edges(
        "deterministic_gate",
        _route_after_gate,
        {
            "human_approval": "human_approval",
            "rejected_terminal": "rejected_terminal",
            "no_action": "no_action",
        },
    )
    builder.add_conditional_edges(
        "human_approval",
        _route_after_human,
        {
            "paper_execute": "paper_execute",
            "rejected_terminal": "rejected_terminal",
        },
    )
    builder.add_edge("paper_execute", END)
    builder.add_edge("no_action", END)
    builder.add_edge("rejected_terminal", END)

    return builder.compile(checkpointer=checkpointer)


def run_minimal_cycle(
    initial_state: FundState,
    *,
    llm_client: LLMClient,
    db_path: str,
) -> dict[str, object]:
    """Run the minimal graph up to END or interrupt() using a SQLite checkpointer at db_path."""
    thread_id = initial_state["thread_id"]
    config = {"configurable": {"thread_id": thread_id}}
    with _get_cycle_lock(db_path, thread_id):
        with SqliteSaver.from_conn_string(db_path) as checkpointer:
            graph = build_minimal_graph(checkpointer, llm_client)
            result = graph.invoke(initial_state, config=config)
            return dict(result)


def resume_minimal_cycle(
    thread_id: str,
    resume_value: object,
    *,
    llm_client: LLMClient,
    db_path: str,
) -> dict[str, object]:
    """Resume an interrupted minimal graph run from SQLite checkpoint with explicit human input."""
    config = {"configurable": {"thread_id": thread_id}}
    # LangGraph 1.3.x treats Command(resume=None) as unset (UnboundLocalError)
    # and Command(resume={}) as an empty interrupt map (stalling at interrupt).
    # Coerce both to a non-boolean dict payload so human_approval_node rejects safely.
    if resume_value is None or (isinstance(resume_value, dict) and not resume_value):
        effective_resume: object = {"human_approved": None}
    else:
        effective_resume = resume_value
    with _get_cycle_lock(db_path, thread_id):
        with SqliteSaver.from_conn_string(db_path) as checkpointer:
            graph = build_minimal_graph(checkpointer, llm_client)
            result = graph.invoke(Command(resume=effective_resume), config=config)
            return dict(result)
