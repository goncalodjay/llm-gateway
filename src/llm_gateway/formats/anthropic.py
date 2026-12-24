import hashlib
import json
from dataclasses import dataclass
from typing import Any

from llm_gateway.formats.breakdown import Breakdown, Parts, Tokens, ToolUse
from llm_gateway.formats.conversation import Conversation, Message
from llm_gateway.formats.sse import complete_event_data

LARGEST_STORABLE_COUNT = 2**63 - 1
REQUEST_PARTS = ("system", "messages", "tools")
THINKING_BLOCKS = ("thinking", "redacted_thinking")
PROVIDER_TOOLS = ("web_search_", "web_fetch_", "code_execution_")
OUTPUT_COUNTS = ("output_tokens", "output_tokens_details")
MALFORMED_EVENT_ERRORS = (ValueError, KeyError, TypeError, AttributeError)
CONTENT_DELTAS = {
    "text_delta": "text",
    "thinking_delta": "thinking",
    "input_json_delta": "partial_json",
}


class UnknownFormat(Exception):
    pass


@dataclass
class AssembledMessage:
    message: dict[str, Any]
    finished: bool
    failed: bool
    output_confirmed: bool


def assemble_stream(stream: str) -> AssembledMessage:
    assembler = _Assembler()
    try:
        for data in complete_event_data(stream):
            assembler.receive(json.loads(data))
        return assembler.result()
    except MALFORMED_EVENT_ERRORS as error:
        raise UnknownFormat from error


def has_content(stream: str) -> bool:
    try:
        return any(_carries_content(json.loads(data)) for data in complete_event_data(stream))
    except MALFORMED_EVENT_ERRORS as error:
        raise UnknownFormat from error


def _carries_content(event: dict[str, Any]) -> bool:
    if event["type"] == "content_block_delta":
        delta = event["delta"]
        return bool(delta.get(CONTENT_DELTAS.get(delta.get("type"), "")))
    if event["type"] == "content_block_start":
        block = event["content_block"]
        return block.get("type") in ("tool_use", "redacted_thinking") or bool(
            block.get("text") or block.get("thinking")
        )
    return False


def break_down(request: Any, response: Any, *, output_confirmed: bool) -> Breakdown:
    requested_model = _text(request.get("model")) if isinstance(request, dict) else None
    if response is None or _is_plain_error(response):
        return Breakdown(recognized=True, requested_model=requested_model)
    if not isinstance(response, dict) or not isinstance(response.get("content"), list):
        return Breakdown(recognized=False, requested_model=requested_model)

    usage = {} if "error" in response else _object(response.get("usage"))
    return Breakdown(
        recognized=True,
        requested_model=requested_model,
        response_model=_text(response.get("model")),
        stop_reason=_text(response.get("stop_reason")),
        tokens=_tokens(usage, output_confirmed),
        web_search_requests=_count(_object(usage.get("server_tool_use")), "web_search_requests"),
        speed=_text(usage.get("speed")),
        inference_geo=_text(usage.get("inference_geo")),
        tool_uses=tuple(
            ToolUse(_text(block.get("name")), _text(block.get("id")))
            for block in response["content"]
            if _block_type(block) == "tool_use"
        ),
    )


def content_parts(request: Any, response: Any) -> Parts:
    parts: Parts = {"params": request, "response": response}
    if isinstance(request, dict):
        parts |= {name: request.get(name) for name in REQUEST_PARTS}
        parts["params"] = {
            name: value for name, value in request.items() if name not in REQUEST_PARTS
        }
    if isinstance(response, dict) and isinstance(response.get("content"), list):
        blocks = response["content"]
        thinking = [block for block in blocks if _block_type(block) in THINKING_BLOCKS]
        parts["response"] = response | {
            "content": [block for block in blocks if _block_type(block) not in THINKING_BLOCKS]
        }
        if thinking:
            parts["thinking"] = [_readable_thinking(block) for block in thinking]
    return parts


def read_conversation(request: Any) -> Conversation | None:
    if not isinstance(request, dict) or not isinstance(request.get("messages"), list):
        return None
    messages = request["messages"]
    history = hashlib.sha256()
    prefix_hashes = []
    for message in messages:
        history.update(_canonical(message))
        prefix_hashes.append(history.hexdigest())
    return Conversation(
        system_texts=_texts(request.get("system")),
        messages=tuple(_message(message) for message in messages),
        prefix_hashes=tuple(prefix_hashes),
        has_agent_tools=_has_agent_tools(request.get("tools")),
    )


def _has_agent_tools(tools: Any) -> bool:
    return isinstance(tools, list) and any(
        not (_text(_block_type(tool)) or "").startswith(PROVIDER_TOOLS) for tool in tools
    )


def _message(message: Any) -> Message:
    fields = _object(message)
    content = fields.get("content")
    blocks = content if isinstance(content, list) else []
    return Message(
        role=_text(fields.get("role")) or "",
        texts=_texts(content),
        has_tool_result=any(_block_type(block) == "tool_result" for block in blocks),
    )


def _texts(content: Any) -> tuple[str, ...]:
    if isinstance(content, str):
        return (_text(content),)
    blocks = content if isinstance(content, list) else []
    texts = (_text(block.get("text")) for block in blocks if _block_type(block) == "text")
    return tuple(text for text in texts if text is not None)


def _canonical(message: Any) -> bytes:
    fields = dict(_object(message))
    content = fields.get("content")
    if isinstance(content, str):
        content = [{"type": "text", "text": content}]
    if isinstance(content, list):
        fields["content"] = [
            {name: value for name, value in block.items() if name != "cache_control"}
            if isinstance(block, dict)
            else block
            for block in content
        ]
    return json.dumps(fields, sort_keys=True).encode() + b"\n"


def _tokens(usage: dict[str, Any], output_confirmed: bool) -> Tokens:
    written = _object(usage.get("cache_creation"))
    written_5m = _count(written, "ephemeral_5m_input_tokens")
    written_1h = _count(written, "ephemeral_1h_input_tokens")
    if written_5m is None and written_1h is None:
        written_5m = _count(usage, "cache_creation_input_tokens")
    output = usage if output_confirmed else {}
    return Tokens(
        input_tokens=_count(usage, "input_tokens"),
        cache_read_tokens=_count(usage, "cache_read_input_tokens"),
        cache_write_5m_tokens=written_5m,
        cache_write_1h_tokens=written_1h,
        output_tokens=_count(output, "output_tokens"),
        thinking_tokens=_count(_object(output.get("output_tokens_details")), "thinking_tokens"),
    )


def _readable_thinking(block: dict[str, Any]) -> dict[str, Any]:
    text = block.get("thinking") or None
    return {"text": text, "hidden": text is None}


def _is_plain_error(response: Any) -> bool:
    return isinstance(response, dict) and "error" in response and "content" not in response


def _block_type(block: Any) -> Any:
    return block.get("type") if isinstance(block, dict) else None


def _object(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _count(values: dict[str, Any], name: str) -> int | None:
    value = values.get(name)
    return value if type(value) is int and 0 <= value <= LARGEST_STORABLE_COUNT else None


def _text(value: Any) -> str | None:
    return value.encode("utf-8", "replace").decode() if isinstance(value, str) else None


class _Assembler:
    def __init__(self) -> None:
        self._message: dict[str, Any] | None = None
        self._blocks: dict[int, dict[str, Any]] = {}
        self._tool_inputs: dict[int, str] = {}
        self._error: Any = None
        self._finished = False
        self._output_confirmed = False

    def receive(self, event: dict[str, Any]) -> None:
        match event["type"]:
            case "message_start":
                self._message = dict(event["message"])
            case "content_block_start":
                self._blocks[event["index"]] = dict(event["content_block"])
            case "content_block_delta":
                self._extend_block(event["index"], event["delta"])
            case "message_delta":
                self._update_message(event)
            case "message_stop":
                self._finished = True
            case "error":
                self._error = event["error"]

    def result(self) -> AssembledMessage:
        failed = self._error is not None
        if self._message is None and not failed:
            raise UnknownFormat
        message = self._message or {}
        for index, partial in self._tool_inputs.items():
            self._blocks[index].update(_tool_input(partial))
        if self._message is not None:
            message["content"] = [self._blocks[index] for index in sorted(self._blocks)]
        if failed:
            message["error"] = self._error
        return AssembledMessage(message, self._finished, failed, self._output_confirmed)

    def _extend_block(self, index: int, delta: dict[str, Any]) -> None:
        block = self._blocks[index]
        if delta["type"] == "input_json_delta":
            self._tool_inputs[index] = self._tool_inputs.get(index, "") + delta["partial_json"]
        elif delta["type"] == "citations_delta":
            block["citations"] = [*(block.get("citations") or []), delta["citation"]]
        else:
            for key, value in delta.items():
                if key == "type":
                    continue
                if isinstance(value, str) and isinstance(block.get(key), str):
                    value = block[key] + value
                block[key] = value

    def _update_message(self, event: dict[str, Any]) -> None:
        if self._message is None:
            raise UnknownFormat
        self._message.update(event["delta"])
        self._update_usage(event.get("usage") or {})
        for key, value in event.items():
            if key not in ("type", "delta", "usage"):
                self._message[key] = value

    def _update_usage(self, reported: dict[str, Any]) -> None:
        known = {name: value for name, value in reported.items() if value is not None}
        if not known:
            return
        previous = self._message.get("usage") or {}
        if not self._output_confirmed:
            previous = {k: v for k, v in previous.items() if k not in OUTPUT_COUNTS}
        self._message["usage"] = previous | known
        self._output_confirmed = True


def _tool_input(partial: str) -> dict[str, Any]:
    if not partial:
        return {}
    try:
        return {"input": json.loads(partial)}
    except ValueError:
        return {"partial_input": partial}
