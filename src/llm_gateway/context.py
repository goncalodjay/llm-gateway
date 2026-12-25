from dataclasses import dataclass
from typing import Any

from llm_gateway.formats.responses import input_items, output_items, shown_messages
from llm_gateway.storage.database import Database


@dataclass(frozen=True)
class Context:
    request: Any
    previous_call_id: str | None = None
    inherited_messages: int = 0
    is_complete: bool = True


def read_context(database: Database, call_id: str) -> Context:
    request = database.read_body(call_id, "request")
    previous = database.previous_call(call_id)
    if previous is None or not isinstance(request, dict):
        return Context(request)

    exchanges: list[list[Any]] = []
    visited = {call_id}
    earlier = previous
    while earlier is not None and earlier.id is not None and earlier.id not in visited:
        visited.add(earlier.id)
        sent = database.read_body(earlier.id, "request")
        received = database.read_body(earlier.id, "response")
        if sent is None or received is None:
            break
        exchanges.append([*input_items(sent), *output_items(received)])
        earlier = database.previous_call(earlier.id)

    inherited = [item for exchange in reversed(exchanges) for item in exchange]
    items = [*inherited, *input_items(request)]
    return Context(
        request=request | {"input": items},
        previous_call_id=previous.id,
        inherited_messages=shown_messages(items, len(inherited)),
        is_complete=earlier is None,
    )
