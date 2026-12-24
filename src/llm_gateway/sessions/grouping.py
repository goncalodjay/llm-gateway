from dataclasses import dataclass
from typing import Literal

from llm_gateway.sessions.context import CallContext

type Thread = Literal["main", "subagent", "secondary"]
type Placement = Literal["join", "open", "adopt"]


@dataclass(frozen=True)
class CurrentTurn:
    text_hash: str | None
    position: int | None
    opened_by_main: bool
    last_main_call_asked_for_tools: bool


def thread_of(context: CallContext, main_history: str | None) -> Thread:
    if context.subagent is not None:
        return "subagent"
    if context.is_housekeeping or not context.history:
        return "secondary"
    if context.has_agent_tools or _continues(context, main_history):
        return "main"
    return "secondary"


def placement_of(
    context: CallContext, thread: Thread, turn: CurrentTurn, main_history: str | None
) -> Placement:
    message = context.user_message
    if thread != "main" or message is None:
        return "join"
    if not turn.opened_by_main and not _continues(context, main_history):
        return "adopt"
    if message.text_hash != turn.text_hash:
        return "open"
    if message.position == turn.position:
        return "join"
    was_compacted = not _continues(context, main_history)
    return "join" if was_compacted and turn.last_main_call_asked_for_tools else "open"


def _continues(context: CallContext, main_history: str | None) -> bool:
    return main_history is not None and main_history in context.history
