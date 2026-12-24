import json
from dataclasses import dataclass
from typing import Any

from llm_gateway.formats.sse import complete_event_data


class UnknownFormat(Exception):
    pass


@dataclass
class AssembledMessage:
    message: dict[str, Any]
    finished: bool
    failed: bool


def assemble_stream(stream: str) -> AssembledMessage:
    assembler = _Assembler()
    try:
        for data in complete_event_data(stream):
            assembler.receive(json.loads(data))
        return assembler.result()
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        raise UnknownFormat from error


class _Assembler:
    def __init__(self) -> None:
        self._message: dict[str, Any] | None = None
        self._blocks: dict[int, dict[str, Any]] = {}
        self._tool_inputs: dict[int, str] = {}
        self._error: Any = None
        self._finished = False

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
        return AssembledMessage(message, self._finished, failed)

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
        usage = {key: value for key, value in event.get("usage", {}).items() if value is not None}
        self._message["usage"] = {**self._message.get("usage", {}), **usage}
        for key, value in event.items():
            if key not in ("type", "delta", "usage"):
                self._message[key] = value


def _tool_input(partial: str) -> dict[str, Any]:
    if not partial:
        return {}
    try:
        return {"input": json.loads(partial)}
    except ValueError:
        return {"partial_input": partial}
