import json
from typing import Any

SESSION = "x-opencode-session"
TOOLS = [{"type": "function", "function": {"name": "read_file", "parameters": {"type": "object"}}}]
USAGE = {
    "prompt_tokens": 1000,
    "completion_tokens": 50,
    "prompt_tokens_details": {"cached_tokens": 600},
    "completion_tokens_details": {"reasoning_tokens": 20},
}


def data(payload: dict[str, Any]) -> bytes:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n".encode()


def chunk(*choices: dict[str, Any], model: str = "glm-5.4", **fields: Any) -> bytes:
    head = {"id": "chat-1", "object": "chat.completion.chunk", "created": 1, "model": model}
    return data(head | {"choices": list(choices)} | fields)


def delta(index: int = 0, **changes: Any) -> dict[str, Any]:
    return {"index": index, "delta": changes, "finish_reason": None}


def end(reason: str = "stop", index: int = 0) -> dict[str, Any]:
    return {"index": index, "delta": {}, "finish_reason": reason}


def call_piece(index: int, arguments: str, **first: Any) -> dict[str, Any]:
    name = {"name": first.pop("name")} if "name" in first else {}
    return first | {"index": index, "function": name | {"arguments": arguments}}


def chat_answer(*texts: str, reason: str = "stop", model: str = "glm-5.4") -> list[bytes]:
    return [
        chunk(delta(role="assistant"), model=model),
        *(chunk(delta(content=text), model=model) for text in texts),
        chunk(end(reason), model=model),
        chunk(model=model, usage=USAGE),
        b"data: [DONE]\n\n",
    ]


def user(text: str) -> dict[str, Any]:
    return {"role": "user", "content": text}


def used_tool(number: int) -> list[dict[str, Any]]:
    function = {"name": "read_file", "arguments": '{"path":"nota.txt"}'}
    call = {"id": f"call_{number}", "type": "function", "function": function}
    return [
        {"role": "assistant", "content": "", "tool_calls": [call]},
        {"role": "tool", "content": "turquesa", "tool_call_id": f"call_{number}"},
    ]
