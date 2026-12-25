import asyncio
import json
from pathlib import Path
from typing import Any

from aiohttp import WSMsgType, web

SESSION = "11111111-0000-0000-0000-000000000001"
MOMENT = 0.005
REAL_CONVERSATION = [
    json.loads(line)
    for line in Path(__file__).with_name("codex_session.jsonl").read_text().splitlines()
]
REAL_REQUESTS = [line["message"] for line in REAL_CONVERSATION if line["from"] == "agent"]


def real_answers() -> list[list[dict[str, Any]]]:
    answers: list[list[dict[str, Any]]] = []
    for line in REAL_CONVERSATION:
        if line["from"] == "agent":
            answers.append([])
        else:
            answers[-1].append(line["message"])
    return answers


def websocket(converse, **headers: str):
    async def respond(request: web.Request) -> web.StreamResponse:
        socket = web.WebSocketResponse(max_msg_size=0, compress=False)
        socket.headers.update(headers)
        await socket.prepare(request)
        await converse(socket)
        return socket

    return respond


def answering(*answers: list[dict[str, Any]]):
    async def converse(socket: web.WebSocketResponse) -> None:
        for answer in answers:
            await socket.receive()
            for message in answer:
                await socket.send_json(message)
        await socket.receive()

    return websocket(converse)


def create(text: str = "Hola", **fields: Any) -> dict[str, Any]:
    item = {"type": "message", "role": "user", "content": [{"type": "input_text", "text": text}]}
    return {"type": "response.create", "model": "gpt-6-sol", "input": [item]} | fields


def created(response_id: str, **fields: Any) -> dict[str, Any]:
    return {"type": "response.created", "response": response(response_id, "in_progress")} | fields


def delta(text: str, **fields: Any) -> dict[str, Any]:
    return {
        "type": "response.output_text.delta",
        "output_index": 0,
        "content_index": 0,
        "delta": text,
    } | fields


def started_message(**fields: Any) -> dict[str, Any]:
    item = {"type": "message", "role": "assistant", "content": []}
    return {"type": "response.output_item.added", "output_index": 0, "item": item} | fields


def completed(
    response_id: str, *texts: str, usage: dict[str, Any] | None = None, **fields: Any
) -> dict[str, Any]:
    output = [
        {
            "type": "message",
            "role": "assistant",
            "content": [{"type": "output_text", "text": text}],
        }
        for text in texts
    ]
    finished = response(response_id, "completed") | {
        "output": output,
        "usage": usage or usage_of(10, 5),
        "service_tier": "default",
    }
    return {"type": "response.completed", "response": finished} | fields


def response(response_id: str, status: str) -> dict[str, Any]:
    return {"id": response_id, "status": status, "model": "gpt-6-sol", "output": []}


def usage_of(
    total: int, output: int, *, read: int = 0, written: int = 0, reasoning: int = 0
) -> dict[str, Any]:
    return {
        "input_tokens": total,
        "input_tokens_details": {"cached_tokens": read, "cache_write_tokens": written},
        "output_tokens": output,
        "output_tokens_details": {"reasoning_tokens": reasoning},
        "total_tokens": total + output,
    }


def connection(agent, gateway, **headers: str):
    return agent.ws_connect(
        f"{gateway.url}/codex/responses",
        headers={"session-id": SESSION, "thread-id": SESSION} | headers,
        max_msg_size=0,
    )


async def converse(socket, *requests: dict[str, Any]) -> list[dict[str, Any]]:
    received = []
    for request in requests:
        await asyncio.sleep(MOMENT)
        await socket.send_json(request)
        while True:
            message = await asyncio.wait_for(socket.receive(), 10)
            assert message.type is WSMsgType.TEXT, message
            received.append(json.loads(message.data))
            if received[-1]["type"] in ("response.completed", "response.failed", "error"):
                break
    return received
