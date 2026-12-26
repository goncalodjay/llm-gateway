import hashlib
import json
from typing import Any

from llm_gateway.formats.breakdown import Breakdown, Parts, Tokens, ToolUse
from llm_gateway.formats.common import (
    MALFORMED_EVENT_ERRORS,
    SPEEDS,
    AssembledMessage,
    ResponseLink,
    UnknownFormat,
    as_object,
    as_text,
    count_in,
    listed,
    type_of,
)
from llm_gateway.formats.conversation import Conversation, Message
from llm_gateway.formats.sse import complete_event_data

END_OF_STREAM = "[DONE]"
INSTRUCTION_ROLES = ("system", "developer")
REASONING_FIELDS = ("reasoning_content", "reasoning")
WRITTEN_FIELDS = (*REASONING_FIELDS, "content", "refusal")
RESENT_WITH_OTHER_VALUES = (*REASONING_FIELDS, "reasoning_details", "cache_control")
SHOWN_AS_BLOCKS = (*REASONING_FIELDS, "content", "tool_calls", "role", "tool_call_id")


def assemble_stream(stream: str) -> AssembledMessage:
    assembler = _Assembler()
    try:
        for data in complete_event_data(stream):
            if data == END_OF_STREAM:
                assembler.was_closed = True
            else:
                assembler.receive(json.loads(data))
        return assembler.result()
    except MALFORMED_EVENT_ERRORS as error:
        raise UnknownFormat from error


def has_content(stream: str) -> bool:
    try:
        return any(
            _carries_content(as_object(choice.get("delta")))
            for data in complete_event_data(stream)
            if data != END_OF_STREAM
            for choice in json.loads(data).get("choices") or []
        )
    except MALFORMED_EVENT_ERRORS as error:
        raise UnknownFormat from error


def _carries_content(delta: dict[str, Any]) -> bool:
    return any(delta.get(field) for field in (*WRITTEN_FIELDS, "tool_calls"))


def break_down(request: Any, response: Any, *, output_confirmed: bool) -> Breakdown:
    requested_model = as_text(as_object(request).get("model"))
    if response is None or _is_plain_error(response):
        return Breakdown(recognized=True, requested_model=requested_model)
    if not isinstance(as_object(response).get("choices"), list):
        return Breakdown(recognized=False, requested_model=requested_model)

    choices = [as_object(choice) for choice in response["choices"]]
    tier = as_text(response.get("service_tier"))
    return Breakdown(
        recognized=True,
        requested_model=requested_model,
        response_model=as_text(response.get("model")),
        stop_reason=next((as_text(choice.get("finish_reason")) for choice in choices), None),
        tokens=_tokens(as_object(response.get("usage")), output_confirmed),
        speed=None if tier is None else SPEEDS.get(tier, tier),
        tool_uses=tuple(
            ToolUse(as_text(_called(call).get("name")), as_text(as_object(call).get("id")))
            for choice in choices
            for call in listed(as_object(choice.get("message")).get("tool_calls"))
        ),
    )


def _tokens(usage: dict[str, Any], output_confirmed: bool) -> Tokens:
    details = as_object(usage.get("prompt_tokens_details"))
    total = count_in(usage, "prompt_tokens")
    read = count_in(details, "cached_tokens")
    written = count_in(details, "cache_write_tokens")
    uncached = None if total is None else total - (read or 0) - (written or 0)
    if uncached is None or uncached < 0:
        uncached = read = written = None
    output = usage if output_confirmed else {}
    return Tokens(
        input_tokens=uncached,
        cache_read_tokens=read,
        cache_write_5m_tokens=written,
        output_tokens=count_in(output, "completion_tokens"),
        thinking_tokens=count_in(
            as_object(output.get("completion_tokens_details")), "reasoning_tokens"
        ),
    )


def link_of(request: Any, response: Any) -> ResponseLink:
    return ResponseLink(response_id=as_text(as_object(response).get("id")))


def content_parts(request: Any, response: Any) -> Parts:
    parts: Parts = {"params": request, "response": response}
    if isinstance(request, dict):
        messages = listed(request.get("messages"))
        parts["system"] = [
            block for item in messages if _instructs(item) for block in _written_blocks(item)
        ] or None
        parts["messages"] = [_as_blocks(item) for item in messages if not _instructs(item)]
        parts["tools"] = [_flat_tool(tool) for tool in listed(request.get("tools"))]
        parts["params"] = {
            name: value for name, value in request.items() if name not in ("messages", "tools")
        }
    if isinstance(response, dict) and isinstance(response.get("choices"), list):
        choices = [as_object(choice) for choice in response["choices"]]
        answers = [as_object(choice.get("message")) for choice in choices]
        parts["response"] = response | {
            "choices": [
                {name: value for name, value in choice.items() if name != "message"}
                for choice in choices
            ],
            "content": [
                block for answer in answers for block in (*_written_blocks(answer), *_calls(answer))
            ],
        }
        reasoning = [text for answer in answers if (text := _reasoning(answer))]
        if reasoning:
            parts["thinking"] = [{"text": text, "hidden": False} for text in reasoning]
    return parts


def _instructs(message: Any) -> bool:
    return as_object(message).get("role") in INSTRUCTION_ROLES


def _as_blocks(message: Any) -> Any:
    if not isinstance(message, dict):
        return message
    others = {name: value for name, value in message.items() if name not in SHOWN_AS_BLOCKS}
    written = _written_blocks(message)
    if message.get("role") == "tool":
        result = {
            "type": "tool_result",
            "tool_use_id": message.get("tool_call_id"),
            "content": written,
        }
        return {"role": "user", "content": [result]} | others
    thinking = _reasoning(message)
    return {
        "role": message.get("role"),
        "content": [
            *([{"type": "thinking", "thinking": thinking}] if thinking else []),
            *written,
            *_calls(message),
        ],
    } | others


def _written_blocks(message: dict[str, Any]) -> list[Any]:
    content = message.get("content") or message.get("refusal")
    if isinstance(content, str):
        return [{"type": "text", "text": content}] if content else []
    return [_block(part) for part in listed(content)]


def _block(part: Any) -> Any:
    url = as_object(as_object(part).get("image_url")).get("url")
    if type_of(part) != "image_url" or not isinstance(url, str):
        return part
    header, comma, data = url.partition(";base64,")
    if not comma or not header.startswith("data:"):
        return {"type": "text", "text": url}
    return {
        "type": "image",
        "source": {"media_type": header.removeprefix("data:"), "data": data},
    }


def _calls(message: dict[str, Any]) -> list[Any]:
    return [
        {
            "type": "tool_use",
            "id": as_object(call).get("id"),
            "name": _called(call).get("name"),
            "input": _arguments(_called(call).get("arguments")),
        }
        for call in listed(message.get("tool_calls"))
    ]


def _called(call: Any) -> dict[str, Any]:
    return as_object(as_object(call).get("function"))


def _arguments(written: Any) -> Any:
    try:
        return json.loads(written)
    except (TypeError, ValueError, RecursionError):
        return written


def _reasoning(message: dict[str, Any]) -> str | None:
    texts = (as_text(message.get(field)) for field in REASONING_FIELDS)
    return next((text for text in texts if text and not text.isspace()), None)


def _flat_tool(tool: Any) -> Any:
    function = as_object(tool).get("function")
    if not isinstance(function, dict):
        return tool
    return {name: value for name, value in tool.items() if name != "function"} | function


def read_conversation(request: Any) -> Conversation | None:
    if not isinstance(request, dict) or not isinstance(request.get("messages"), list):
        return None
    messages = [item for item in request["messages"] if not _instructs(item)]
    history = hashlib.sha256()
    prefix_hashes = []
    for message in messages:
        history.update(_canonical(message))
        prefix_hashes.append(history.hexdigest())
    return Conversation(
        system_texts=tuple(
            text for item in request["messages"] if _instructs(item) for text in _texts(item)
        ),
        messages=tuple(
            Message(
                role=as_text(as_object(message).get("role")) or "",
                texts=_texts(message),
                has_tool_result=as_object(message).get("role") == "tool",
            )
            for message in messages
        ),
        prefix_hashes=tuple(prefix_hashes),
        has_agent_tools=bool(listed(request.get("tools"))),
    )


def _texts(message: Any) -> tuple[str, ...]:
    content = as_object(message).get("content")
    parts = [{"text": content}] if isinstance(content, str) else listed(content)
    texts = (as_text(as_object(part).get("text")) for part in parts)
    return tuple(text for text in texts if text is not None)


def _canonical(message: Any) -> bytes:
    fields = {
        name: value
        for name, value in as_object(message).items()
        if name not in RESENT_WITH_OTHER_VALUES and value not in (None, "", [])
    }
    if isinstance(fields.get("content"), str):
        fields["content"] = [{"type": "text", "text": fields["content"]}]
    if isinstance(fields.get("content"), list):
        fields["content"] = [
            {name: value for name, value in part.items() if name != "cache_control"}
            if isinstance(part, dict)
            else part
            for part in fields["content"]
        ]
    return json.dumps(fields, sort_keys=True).encode() + b"\n"


def _is_plain_error(response: Any) -> bool:
    return isinstance(response, dict) and "error" in response and "choices" not in response


class _Assembler:
    def __init__(self) -> None:
        self.was_closed = False
        self._response: dict[str, Any] = {}
        self._choices: dict[int, dict[str, Any]] = {}
        self._calls: dict[int, dict[int, dict[str, Any]]] = {}

    def receive(self, chunk: dict[str, Any]) -> None:
        for name, value in chunk.items():
            if name != "choices" and value is not None:
                self._response[name] = value
        for received in chunk.get("choices") or []:
            index = received.get("index", 0)
            choice = self._choices.setdefault(
                index, {"index": index, "message": {}, "finish_reason": None}
            )
            for name, value in received.items():
                if name != "delta" and value is not None:
                    choice[name] = value
            self._extend(index, choice["message"], received.get("delta") or {})

    def _extend(self, index: int, message: dict[str, Any], delta: dict[str, Any]) -> None:
        for name, value in delta.items():
            if value is None:
                continue
            if name == "tool_calls":
                self._extend_calls(index, value)
            elif name in WRITTEN_FIELDS:
                message[name] = message.get(name, "") + value
            elif isinstance(value, list):
                message[name] = [*message.get(name, []), *value]
            else:
                message[name] = value

    def _extend_calls(self, index: int, pieces: list[dict[str, Any]]) -> None:
        calls = self._calls.setdefault(index, {})
        for position, piece in enumerate(pieces):
            call = calls.setdefault(
                piece.get("index", position), {"function": {"name": None, "arguments": ""}}
            )
            function = piece.get("function") or {}
            call["function"]["name"] = function.get("name") or call["function"]["name"]
            call["function"]["arguments"] += function.get("arguments") or ""
            for name, value in piece.items():
                if name not in ("index", "function") and value:
                    call[name] = value

    def result(self) -> AssembledMessage:
        failed = "error" in self._response
        if not self._choices and not failed:
            raise UnknownFormat
        for index, calls in self._calls.items():
            self._choices[index]["message"]["tool_calls"] = [calls[key] for key in sorted(calls)]
        choices = [self._choices[index] for index in sorted(self._choices)]
        finished = self.was_closed or all(choice["finish_reason"] for choice in choices)
        message = self._response | {"object": "chat.completion"}
        if choices:
            message["choices"] = choices
        return AssembledMessage(
            message, finished=finished, failed=failed, output_confirmed=finished
        )
