"""The negotiation graph (PLAN section 4): only the wiring. Each node lives in `nodes/`.

    understand -> spam | withdraw | post_close | ack | decline | close | negotiate | noop
    negotiate  -> reply (offer | ask | decline) | escalate
    close_deal -> reply (confirm) | escalate | negotiate
    reply      -> guard -> commit (offer / agreement) -> end | understand | escalate
    prepare_escalation -> await_creator (interrupt) -> apply_answer
    apply_answer -> reply | understand | negotiate

Design rules:
* the domain tables are the truth; each node re-reads them (`load_ctx`). The checkpoint
  only holds control flow: which phase, which escalation, staged decisions;
* node names, state keys and route values are part of saved checkpoints: renaming one
  breaks conversations that are waiting for the creator;
* only `services/commit.py` creates offers and agreements; the nodes just ask it.
"""

from collections.abc import Awaitable, Callable
from typing import Any

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph

from app.agent.nodes.common import tracer_of
from app.agent.nodes.escalation import apply_answer, await_creator, post_close, prepare_escalation
from app.agent.nodes.intake import ack_closed, mark_spam, understand, withdraw
from app.agent.nodes.negotiate import close_deal, negotiate
from app.agent.nodes.reply import reply
from app.agent.state import Deps, State
from app.agent.tracing import Tracer

__all__ = ["Deps", "State", "build_graph"]

Node = Callable[[State, Tracer, Deps], Awaitable[dict[str, Any]]]

TRACED_NODES: list[tuple[str, Node]] = [
    ("understand", understand),
    ("mark_spam", mark_spam),
    ("withdraw", withdraw),
    ("ack_closed", ack_closed),
    ("negotiate", negotiate),
    ("close_deal", close_deal),
    ("reply", reply),
    ("prepare_escalation", prepare_escalation),
    ("post_close", post_close),
    ("apply_answer", apply_answer),
]


def traced(name: str, fn: Node, deps: Deps):
    """Run a node inside a `node` span of the trace (agent_events)."""

    async def wrapper(state: State) -> dict[str, Any]:
        tr = tracer_of(state)
        async with tr.span("node", name, input={"route": state.get("route")}) as sp:
            out = await fn(state, tr, deps)
            sp.output = {
                k: v for k, v in out.items() if k in ("route", "language", "escalation_id")
            }
            return out

    return wrapper


def _route(state: State) -> str:
    return state["route"]


def build_graph(deps: Deps, checkpointer: BaseCheckpointSaver):
    g = StateGraph(State)
    for name, fn in TRACED_NODES:
        g.add_node(name, traced(name, fn, deps))
    g.add_node("await_creator", await_creator)  # untraced: it only interrupts

    g.add_edge(START, "understand")
    g.add_conditional_edges(
        "understand",
        _route,
        {
            "spam": "mark_spam",
            "withdraw": "withdraw",
            "post_close": "post_close",
            "close": "close_deal",
            "negotiate": "negotiate",
            "decline": "reply",
            "noop": END,
            "ack": "ack_closed",
        },
    )
    g.add_edge("mark_spam", END)
    g.add_edge("ack_closed", END)
    g.add_edge("withdraw", END)
    g.add_conditional_edges(
        "negotiate", _route, {"reply": "reply", "escalate": "prepare_escalation"}
    )
    g.add_conditional_edges(
        "close_deal",
        _route,
        {"reply": "reply", "escalate": "prepare_escalation", "negotiate": "negotiate"},
    )
    g.add_conditional_edges(
        "reply",
        _route,
        {"escalate": "prepare_escalation", "understand": "understand", "end": END},
    )
    g.add_edge("post_close", "prepare_escalation")
    g.add_edge("prepare_escalation", "await_creator")
    g.add_edge("await_creator", "apply_answer")
    g.add_conditional_edges(
        "apply_answer",
        _route,
        {"reply": "reply", "understand": "understand", "negotiate": "negotiate"},
    )
    return g.compile(checkpointer=checkpointer)
