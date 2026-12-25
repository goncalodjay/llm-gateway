import hashlib
import json
from itertools import takewhile
from typing import Any

from llm_gateway.formats.breakdown import Breakdown, Parts, Tokens, ToolUse
from llm_gateway.formats.common import (
    MALFORMED_EVENT_ERRORS,
    AssembledMessage,
    ResponseLink,
    UnknownFormat,
    as_object,
    as_text,
    count_in,
    type_of,
)
from llm_gateway.formats.conversation import Conversation, Message
from llm_gateway.formats.sse import complete_event_data

FINAL_EVENTS = ("response.completed", "response.incomplete", "response.failed", "error")
FAILED_EVENTS = ("response.failed", "error")
TOOLS_ITEM = "additional_tools"
INSTRUCTION_ROLES = ("developer", "system")
SPEEDS = {"auto": "standard", "default": "standard", "priority": "fast"}
PROVIDER_TOOLS = (
    "web_search",
    "file_search",
    "code_interpreter",
    "image_generation",
    "mcp",
)
TEXT_DELTAS = {
    "response.output_text.delta": ("content", "content_index", "output_text", "text"),
    "response.refusal.delta": ("content", "content_index", "refusal", "refusal"),
    "response.reasoning_text.delta": ("content", "content_index", "reasoning_text", "text"),
    "response.reasoning_summary_text.delta": ("summary", "summary_index", "summary_text", "text"),
}
FIELD_DELTAS = {
    "response.function_call_arguments.delta": "arguments",
    "response.custom_tool_call_input.delta": "input",
}
RESENT_WITH_OTHER_VALUES = ("id", "status", "phase", "metadata")
RESENT_CONTENT_WITH_OTHER_VALUES = ("annotations", "logprobs")
AGENT_METADATA = "internal_chat_message_metadata_passthrough"
REQUEST_METADATA = "x-codex-turn-metadata"


def assemble_stream(stream: str) -> AssembledMessage:
    assembler = _Assembler()
    try:
        for event in _events(stream):
            assembler.receive(event)
        return assembler.result()
    except (*MALFORMED_EVENT_ERRORS, IndexError) as error:
        raise UnknownFormat from error


def has_content(stream: str) -> bool:
    try:
        return any(_carries_content(event) for event in _events(stream))
    except MALFORMED_EVENT_ERRORS as error:
        raise UnknownFormat from error


def _events(stream: str) -> list[dict[str, Any]]:
    events = (json.loads(data) for data in complete_event_data(stream) if data != "[DONE]")
    return [event for event in events if isinstance(type_of(event), str)]


def _carries_content(event: dict[str, Any]) -> bool:
    if event["type"] in TEXT_DELTAS or event["type"] in FIELD_DELTAS:
        return bool(event.get("delta"))
    return event["type"] == "response.output_item.added" and _is_tool_call(event["item"])


def break_down(request: Any, response: Any, *, output_confirmed: bool) -> Breakdown:
    requested_model = as_text(as_object(request).get("model"))
    if response is None or _is_plain_error(response):
        return Breakdown(recognized=True, requested_model=requested_model)
    if not isinstance(response, dict) or not isinstance(response.get("output"), list):
        return Breakdown(recognized=False, requested_model=requested_model)

    searches = as_object(as_object(response.get("tool_usage")).get("web_search"))
    tier = as_text(response.get("service_tier"))
    return Breakdown(
        recognized=True,
        requested_model=requested_model,
        response_model=as_text(response.get("model")),
        stop_reason=as_text(as_object(response.get("incomplete_details")).get("reason"))
        or as_text(response.get("status")),
        tokens=_tokens(as_object(response.get("usage")) if output_confirmed else {}),
        web_search_requests=count_in(searches, "num_requests"),
        speed=None if tier is None else SPEEDS.get(tier, tier),
        tool_uses=tuple(
            ToolUse(_tool_name(item), as_text(item.get("call_id")))
            for item in response["output"]
            if _is_tool_call(item)
        ),
    )


def _tokens(usage: dict[str, Any]) -> Tokens:
    details = as_object(usage.get("input_tokens_details"))
    written = as_object(details.get("cache_write_tokens_details"))
    reported_total = count_in(usage, "input_tokens")
    read = count_in(details, "cached_tokens")
    all_written = count_in(details, "cache_write_tokens")
    long_lived = short_lived = None
    if all_written is not None:
        long_lived = count_in(written, "ttl_12h_tokens")
        short_lived = all_written - (long_lived or 0)
    uncached = None
    if reported_total is not None:
        uncached = reported_total - (read or 0) - (all_written or 0)
    if uncached is None or uncached < 0 or (short_lived or 0) < 0:
        uncached = read = short_lived = long_lived = None
    return Tokens(
        input_tokens=uncached,
        cache_read_tokens=read,
        cache_write_5m_tokens=short_lived,
        cache_write_1h_tokens=long_lived,
        output_tokens=count_in(usage, "output_tokens"),
        thinking_tokens=count_in(
            as_object(usage.get("output_tokens_details")), "reasoning_tokens"
        ),
    )


def link_of(request: Any, response: Any) -> ResponseLink:
    return ResponseLink(
        response_id=as_text(as_object(response).get("id")),
        previous_response_id=as_text(as_object(request).get("previous_response_id")),
    )


def input_items(request: Any) -> list[Any]:
    sent = as_object(request).get("input")
    if isinstance(sent, str):
        return [{"type": "message", "role": "user", "content": sent}]
    return sent if isinstance(sent, list) else []


def output_items(response: Any) -> list[Any]:
    received = as_object(response).get("output")
    return received if isinstance(received, list) else []


def content_parts(request: Any, response: Any) -> Parts:
    parts: Parts = {"params": request, "response": response}
    if isinstance(request, dict):
        items = input_items(request)
        first_message = _first_message(items)
        system = [request.get("instructions"), *_leading_instructions(items)]
        parts["system"] = [{"type": "text", "text": text} for text in system if text] or None
        parts["messages"] = [item for item in items[first_message:] if _is_shown(item)]
        parts["tools"] = [
            tool
            for declared in _declared_tools(request, items)
            for tool in _without_namespace(declared)
        ]
        parts["params"] = {
            name: value
            for name, value in request.items()
            if name not in ("input", "instructions", "tools")
        }
    if isinstance(response, dict) and isinstance(response.get("output"), list):
        reasoning = [item for item in response["output"] if type_of(item) == "reasoning"]
        parts["response"] = response | {
            "output": [item for item in response["output"] if type_of(item) != "reasoning"]
        }
        if reasoning:
            parts["thinking"] = [_readable_reasoning(item) for item in reasoning]
    return parts


def shown_messages(items: list[Any], before: int) -> int:
    return sum(_is_shown(item) for item in items[_first_message(items) : before])


def _first_message(items: list[Any]) -> int:
    return sum(1 for _ in takewhile(lambda item: not _is_shown(item) or _instructs(item), items))


def _leading_instructions(items: list[Any]) -> list[str]:
    return [text for item in items[: _first_message(items)] for text in _texts(item)]


def _instructs(item: Any) -> bool:
    return as_object(item).get("role") in INSTRUCTION_ROLES


def _is_shown(item: Any) -> bool:
    return type_of(item) != TOOLS_ITEM


def _declared_tools(request: dict[str, Any], items: list[Any]) -> list[Any]:
    return [
        *_listed(request.get("tools")),
        *(tool for item in items for tool in _tools_in(item)),
    ]


def _tools_in(item: Any) -> list[Any]:
    return _listed(item.get("tools")) if type_of(item) == TOOLS_ITEM else []


def _without_namespace(tool: Any) -> list[Any]:
    if type_of(tool) != "namespace" or not isinstance(tool.get("tools"), list):
        return [tool]
    return [
        inner | {"name": f"{tool.get('name')}.{inner.get('name')}"}
        if isinstance(inner, dict)
        else inner
        for inner in tool["tools"]
    ]


def read_conversation(request: Any) -> Conversation | None:
    if not isinstance(request, dict) or not isinstance(request.get("input"), (list, str)):
        return None
    items = input_items(request)
    history = hashlib.sha256()
    prefix_hashes = []
    for item in items:
        history.update(_canonical(item))
        prefix_hashes.append(history.hexdigest())
    declared = _declared_tools(request, items)
    return Conversation(
        system_texts=tuple(
            text for text in (as_text(request.get("instructions")),) if text is not None
        ),
        messages=tuple(_message(item) for item in items),
        prefix_hashes=tuple(prefix_hashes),
        has_agent_tools=any(not _runs_at_the_provider(type_of(tool)) for tool in declared),
        purpose=_purpose(request),
    )


def _message(item: Any) -> Message:
    fields = as_object(item)
    return Message(
        role=as_text(fields.get("role")) or "",
        texts=_texts(item),
        has_tool_result=(as_text(type_of(item)) or "").endswith("_output"),
        typed_texts=_typed_texts(fields),
    )


def _texts(item: Any) -> tuple[str, ...]:
    content = as_object(item).get("content")
    if isinstance(content, str):
        return (as_text(content),)
    texts = (as_text(as_object(part).get("text")) for part in _listed(content))
    return tuple(text for text in texts if text is not None)


def _typed_texts(item: dict[str, Any]) -> tuple[str, ...] | None:
    content = item.get("content")
    kinds = as_object(item.get(AGENT_METADATA)).get("content_item_kinds")
    if not isinstance(kinds, list) or not isinstance(content, list) or len(kinds) != len(content):
        return None
    texts = (
        as_text(as_object(part).get("text"))
        for part, kind in zip(content, kinds)
        if isinstance(kind, str) and kind.startswith("user.")
    )
    return tuple(text for text in texts if text is not None)


def _purpose(request: dict[str, Any]) -> str | None:
    metadata = as_object(request.get("client_metadata")).get(REQUEST_METADATA)
    try:
        return as_text(as_object(json.loads(metadata)).get("request_kind"))
    except (TypeError, ValueError, RecursionError):
        return None


def _canonical(item: Any) -> bytes:
    fields = {
        name: value
        for name, value in as_object(item).items()
        if name not in RESENT_WITH_OTHER_VALUES
        and name != AGENT_METADATA
        and value not in (None, [])
    }
    if isinstance(fields.get("content"), list):
        fields["content"] = [
            {
                name: value
                for name, value in part.items()
                if name not in RESENT_CONTENT_WITH_OTHER_VALUES
            }
            if isinstance(part, dict)
            else part
            for part in fields["content"]
        ]
    return json.dumps(fields, sort_keys=True).encode() + b"\n"


def _readable_reasoning(item: dict[str, Any]) -> dict[str, Any]:
    pieces = [*_listed(item.get("summary")), *_listed(item.get("content"))]
    texts = [as_text(as_object(piece).get("text")) for piece in pieces]
    text = "\n\n".join(filter(None, texts)) or None
    return {"text": text, "hidden": text is None}


def _is_plain_error(response: Any) -> bool:
    return (
        isinstance(response, dict)
        and "output" not in response
        and ("error" in response or "detail" in response)
    )


def _is_tool_call(item: Any) -> bool:
    kind = as_text(type_of(item)) or ""
    return kind.endswith("_call") and not _runs_at_the_provider(kind)


def _runs_at_the_provider(kind: Any) -> bool:
    return isinstance(kind, str) and kind.startswith(PROVIDER_TOOLS)


def _tool_name(item: dict[str, Any]) -> str | None:
    name, namespace = as_text(item.get("name")), as_text(item.get("namespace"))
    if name is None:
        return as_text(item["type"]).removesuffix("_call")
    return f"{namespace}.{name}" if namespace else name


def _listed(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


class _Assembler:
    def __init__(self) -> None:
        self._response: dict[str, Any] | None = None
        self._items: dict[int, dict[str, Any]] = {}
        self._error: dict[str, Any] | None = None
        self._final: str | None = None

    def receive(self, event: dict[str, Any]) -> None:
        kind = event["type"]
        if kind == "error":
            self._error = event
        elif kind in ("response.output_item.added", "response.output_item.done"):
            self._items[event["output_index"]] = dict(event["item"])
        elif kind in TEXT_DELTAS:
            self._extend_text(event, *TEXT_DELTAS[kind])
        elif kind in FIELD_DELTAS:
            item, field = self._items[event["output_index"]], FIELD_DELTAS[kind]
            item[field] = (item.get(field) or "") + event["delta"]
        elif kind in FINAL_EVENTS or kind in ("response.created", "response.in_progress"):
            self._response = dict(event["response"])
        if kind in FINAL_EVENTS:
            self._final = kind

    def result(self) -> AssembledMessage:
        if self._response is None and self._error is None:
            raise UnknownFormat
        message = dict(self._response or {})
        if self._response is not None and not message.get("output"):
            message["output"] = [self._items[index] for index in sorted(self._items)]
        if self._error is not None:
            message["error"] = self._error.get("error") or self._error
        return AssembledMessage(
            message,
            finished=self._final is not None,
            failed=self._final in FAILED_EVENTS,
            output_confirmed=self._final is not None,
        )

    def _extend_text(
        self, event: dict[str, Any], section: str, position: str, part_type: str, field: str
    ) -> None:
        item = self._items[event["output_index"]]
        parts = item[section] = [dict(part) for part in item.get(section) or []]
        while len(parts) <= event[position]:
            parts.append({"type": part_type, field: ""})
        parts[event[position]][field] += event["delta"]
