import os
import threading

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command

from src.agents import (
    make_fundamental_analyst_node,
    make_household_cfo_node,
    make_macro_news_strategist_node,
    make_portfolio_manager_node,
    make_skeptic_reviewer_node,
)
from src.graph_nodes import (
    deterministic_gate_node,
    human_approval_node,
    make_paper_execute_node,
    no_action_node,
    prepare_context_node,
    rejected_terminal_node,
)
from src.llm import LLMClient
from src.schemas import FundState, clamp_max_revisions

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


def _route_after_prepare(state: FundState) -> str | list[str]:
    if state.get("route") == "no_action":
        return "no_action"
    return ["household_cfo", "macro_news_strategist", "fundamental_analyst"]


def _route_after_skeptic(state: FundState) -> str:
    if state.get("route") == "no_action":
        return "no_action"
    for key in ("cfo_brief", "macro_brief", "fundamental_brief", "skeptic_review"):
        brief = state.get(key)
        if not isinstance(brief, dict) or brief.get("status") != "ok":
            return "no_action"
    return "portfolio_manager"


def _route_after_pm(state: FundState) -> str:
    if state.get("route") == "no_action" or state.get("proposal") is None:
        return "no_action"
    return "deterministic_gate"


def _route_after_gate(state: FundState) -> str:
    route = state.get("route")
    if route == "awaiting_human_approval":
        return "human_approval"
    if route == "revise":
        policy = state.get("policy")
        try:
            max_rev = clamp_max_revisions(policy.get("max_revisions", 0)) if isinstance(policy, dict) else 0
        except ValueError:
            max_rev = 0
        rev_count = state.get("revision_count", 0)
        if type(rev_count) is int and 1 <= rev_count <= max_rev:
            return "portfolio_manager"
        return "rejected_terminal"
    if route in {"risk_rejected", "compliance_rejected"}:
        return "rejected_terminal"
    return "no_action"


def _route_after_human(state: FundState) -> str:
    if state.get("route") == "paper_execute" and state.get("human_approved") is True:
        return "paper_execute"
    return "rejected_terminal"


def build_committee_graph(checkpointer, llm_client: LLMClient):
    """Build and compile the Phase 1 5-agent committee StateGraph(FundState)."""
    builder = StateGraph(FundState)
    builder.add_node("prepare_context", prepare_context_node)
    builder.add_node("household_cfo", make_household_cfo_node(llm_client))
    builder.add_node("macro_news_strategist", make_macro_news_strategist_node(llm_client))
    builder.add_node("fundamental_analyst", make_fundamental_analyst_node(llm_client))
    builder.add_node("skeptic_reviewer", make_skeptic_reviewer_node(llm_client))
    builder.add_node("portfolio_manager", make_portfolio_manager_node(llm_client))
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
            "household_cfo": "household_cfo",
            "macro_news_strategist": "macro_news_strategist",
            "fundamental_analyst": "fundamental_analyst",
        },
    )
    builder.add_edge(
        ["household_cfo", "macro_news_strategist", "fundamental_analyst"],
        "skeptic_reviewer",
    )
    builder.add_conditional_edges(
        "skeptic_reviewer",
        _route_after_skeptic,
        {
            "no_action": "no_action",
            "portfolio_manager": "portfolio_manager",
        },
    )
    builder.add_conditional_edges(
        "portfolio_manager",
        _route_after_pm,
        {
            "no_action": "no_action",
            "deterministic_gate": "deterministic_gate",
        },
    )
    builder.add_conditional_edges(
        "deterministic_gate",
        _route_after_gate,
        {
            "portfolio_manager": "portfolio_manager",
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


def run_committee_cycle(
    initial_state: FundState,
    *,
    llm_client: LLMClient,
    db_path: str,
) -> dict[str, object]:
    """Run the 5-agent committee graph up to END or interrupt() using a SQLite checkpointer."""
    thread_id = initial_state["thread_id"]
    config = {"configurable": {"thread_id": thread_id}}
    with _get_cycle_lock(db_path, thread_id):
        with SqliteSaver.from_conn_string(db_path) as checkpointer:
            graph = build_committee_graph(checkpointer, llm_client)
            result = graph.invoke(initial_state, config=config)
            return dict(result)


def resume_committee_cycle(
    thread_id: str,
    resume_value: object,
    *,
    llm_client: LLMClient,
    db_path: str,
) -> dict[str, object]:
    """Resume an interrupted committee graph run from SQLite checkpoint with explicit human input."""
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
            graph = build_committee_graph(checkpointer, llm_client)
            result = graph.invoke(Command(resume=effective_resume), config=config)
            return dict(result)
