"""What the graph carries between nodes, and what every node receives.

The checkpoint holds only control flow (which phase, which escalation, staged decisions);
the domain tables are the truth and each node re-reads them. Do not rename keys or route
values: checkpoints of conversations waiting for the creator refer to them.
"""

from dataclasses import dataclass
from typing import Any, Literal, TypedDict

from app.agent.llm import LLMs
from app.config import Settings

# Every value a node may put in `route`, i.e. every edge of the graph (see graph.py).
Route = Literal[
    "noop",  # nothing new to process
    "ack",  # after the close: a "thanks" needs no answer
    "spam",
    "withdraw",
    "post_close",  # after the close: a real request goes to the creator
    "post_close_escalation",
    "decline",
    "close",
    "negotiate",
    "reply",
    "escalate",
    "understand",  # the brand wrote meanwhile: read it before answering
    "await",
    "end",
]


class State(TypedDict, total=False):
    conversation_id: str
    input_id: str
    run_id: str
    thread_id: str
    route: Route
    language: str
    upto_seq: int
    action: dict[str, Any] | None
    stage: dict[str, Any] | None
    acceptance_message_id: str | None
    escalation_id: str | None
    escalation_kind: str | None
    creator_note: str | None
    answer: dict[str, Any] | None
    result: dict[str, Any] | None
    esc_n: int


@dataclass
class Deps:
    llms: LLMs
    settings: Settings
