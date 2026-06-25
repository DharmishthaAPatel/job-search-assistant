"""LangGraph graph definition — nodes, edges, and conditional routing."""
from __future__ import annotations

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

from agent.state import AgentState
from agent.nodes import (
    fetch_emails,
    classify_email,
    check_calendar,
    create_event,
    draft_followup,
    log_to_sheet,
    send_followup,
    advance_email,
)


# ---------------------------------------------------------------------------
# Routing predicates
# ---------------------------------------------------------------------------

def _has_emails(state: AgentState) -> str:
    """After fetch: route to classify if we have emails, else end."""
    if state.get("current_email"):
        return "classify_email"
    return END


def _route_classification(state: AgentState) -> str:
    """After classify: fan-out based on category."""
    category = state.get("email_classification", "noise")
    if category == "interview_request":
        return "check_calendar"
    if category in ("new_opportunity", "follow_up_needed"):
        return "log_to_sheet"
    # noise or unknown → skip to next email
    return "advance_email"


def _route_calendar(state: AgentState) -> str:
    """After calendar check: conflict → draft conflict reply, else book."""
    if state.get("has_conflict"):
        return "draft_followup"
    return "create_event"


def _after_log(state: AgentState) -> str:
    """After sheet logging: draft follow-up for interview/follow-up emails, else advance."""
    category = state.get("email_classification", "")
    if category in ("follow_up_needed", "interview_request"):
        return "draft_followup"
    return "advance_email"


def _more_emails(state: AgentState) -> str:
    """After advancing: loop back if more emails remain."""
    if state.get("current_email"):
        return "classify_email"
    return END


# ---------------------------------------------------------------------------
# Graph builder
# ---------------------------------------------------------------------------

def build_graph(interrupt_before_send: bool = True) -> StateGraph:
    builder = StateGraph(AgentState)

    # Register nodes
    builder.add_node("fetch_emails", fetch_emails)
    builder.add_node("classify_email", classify_email)
    builder.add_node("check_calendar", check_calendar)
    builder.add_node("create_event", create_event)
    builder.add_node("log_to_sheet", log_to_sheet)
    builder.add_node("draft_followup", draft_followup)
    builder.add_node("send_followup", send_followup)
    builder.add_node("advance_email", advance_email)

    # Edges
    builder.add_edge(START, "fetch_emails")
    builder.add_conditional_edges("fetch_emails", _has_emails)
    builder.add_conditional_edges("classify_email", _route_classification)
    builder.add_conditional_edges("check_calendar", _route_calendar)
    builder.add_edge("create_event", "log_to_sheet")
    builder.add_conditional_edges("log_to_sheet", _after_log)
    builder.add_edge("draft_followup", "send_followup")
    builder.add_edge("send_followup", "advance_email")
    builder.add_conditional_edges("advance_email", _more_emails)

    checkpointer = MemorySaver()
    interrupt_nodes = ["send_followup"] if interrupt_before_send else []

    return builder.compile(
        checkpointer=checkpointer,
        interrupt_before=interrupt_nodes,
    )
