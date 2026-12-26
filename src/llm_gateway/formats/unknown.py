from typing import Any

from llm_gateway.formats.breakdown import Breakdown, Parts
from llm_gateway.formats.common import AssembledMessage, ResponseLink, UnknownFormat
from llm_gateway.formats.conversation import Conversation


def assemble_stream(stream: str) -> AssembledMessage:
    raise UnknownFormat


def has_content(stream: str) -> bool:
    raise UnknownFormat


def break_down(request: Any, response: Any, *, output_confirmed: bool) -> Breakdown:
    return Breakdown(recognized=False)


def link_of(request: Any, response: Any) -> ResponseLink:
    return ResponseLink()


def content_parts(request: Any, response: Any) -> Parts:
    return {"params": request, "response": response}


def read_conversation(request: Any) -> Conversation | None:
    return None
