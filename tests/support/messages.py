import json
from typing import Any

from tests.support.provider import answers, event, message_events, streams

USAGE = {
    "input_tokens": 12,
    "cache_read_input_tokens": 9000,
    "cache_creation_input_tokens": 400,
    "cache_creation": {"ephemeral_5m_input_tokens": 300, "ephemeral_1h_input_tokens": 100},
    "output_tokens": 450,
    "output_tokens_details": {"thinking_tokens": 200},
    "server_tool_use": {"web_search_requests": 3},
}
THINKING = {"type": "thinking", "thinking": "A ver...", "signature": "firma"}
TEXT = {"type": "text", "text": "Miro el archivo"}
READ = {"type": "tool_use", "id": "t1", "name": "Read", "input": {"file": "a.py"}}
BASH = {"type": "tool_use", "id": "t2", "name": "Bash", "input": {"command": "ls"}}


def a_message(*blocks: dict[str, Any], usage: dict[str, Any] | None = USAGE, **changes: Any):
    return {
        "id": "msg_1",
        "type": "message",
        "role": "assistant",
        "model": "claude-opus-5-6-20260901",
        "content": list(blocks),
        "stop_reason": "tool_use",
        "usage": usage,
    } | changes


def answers_whole(message: dict[str, Any]):
    return answers(200, json.dumps(message).encode())


def answers_streaming(message: dict[str, Any]):
    start = message | {
        "content": [],
        "stop_reason": None,
        "usage": message["usage"] and message["usage"] | {"output_tokens": 1},
    }
    return streams(
        event("message_start", message=start),
        *(chunk for index, block in enumerate(message["content"]) for chunk in _sent(index, block)),
        event(
            "message_delta",
            delta={"stop_reason": message["stop_reason"]},
            usage=message["usage"],
        ),
        event("message_stop"),
    )


def _sent(index: int, block: dict[str, Any]) -> list[bytes]:
    match block["type"]:
        case "text":
            empty = block | {"text": ""}
            deltas = [{"type": "text_delta", "text": block["text"]}]
        case "thinking":
            empty = block | {"thinking": "", "signature": ""}
            deltas = [
                {"type": "thinking_delta", "thinking": block["thinking"]},
                {"type": "signature_delta", "signature": block["signature"]},
            ]
        case "tool_use":
            empty = block | {"input": {}}
            deltas = [{"type": "input_json_delta", "partial_json": json.dumps(block["input"])}]
        case _:
            empty, deltas = block, []
    return [
        event("content_block_start", index=index, content_block=empty),
        *(event("content_block_delta", index=index, delta=delta) for delta in deltas),
        event("content_block_stop", index=index),
    ]


def with_output_counts(*counts: int):
    start, *content, _, stop = message_events("Hola")
    updates = [event("message_delta", delta={}, usage={"output_tokens": n}) for n in counts]
    return streams(start, *content, *updates, stop)
