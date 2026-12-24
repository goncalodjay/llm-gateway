import asyncio
import json
from typing import Any

from aiohttp import web

from tests.support.gateway import Gateway
from tests.support.messages import READ, TEXT, a_message

TOOLS = [{"name": "Read"}]
DISTINCT_START_SECONDS = 0.002
CONTEXT = "<system-reminder>\nContexto automático\n</system-reminder>\n"
ENVIRONMENT = {
    "role": "system",
    "content": [
        {"type": "text", "text": "# Entorno\n - Primary working directory: /home/u/dev/app\n - Git"}
    ],
}


def user(text: str) -> dict[str, Any]:
    return {
        "role": "user",
        "content": [{"type": "text", "text": CONTEXT}, {"type": "text", "text": text}],
    }


def assistant(text: str) -> dict[str, Any]:
    return {"role": "assistant", "content": [{"type": "text", "text": text}]}


def used_tool(number: int) -> list[dict[str, Any]]:
    result = {"type": "tool_result", "tool_use_id": f"t{number}", "content": f"resultado {number}"}
    return [
        {"role": "assistant", "content": [READ | {"id": f"t{number}"}]},
        {"role": "user", "content": [result]},
    ]


async def answer_as_asked(request: web.Request) -> web.StreamResponse:
    asked = json.loads(await request.read())["metadata"]
    await asyncio.sleep(asked["pause"])
    message = a_message(
        TEXT,
        stop_reason=asked["stop"],
        model=asked["model"],
        usage={"input_tokens": asked["input"], "output_tokens": 0},
    )
    return web.json_response(message)


class Talk:
    def __init__(self, gateway: Gateway, agent) -> None:
        self._gateway = gateway
        self._agent = agent
        self.sent = 0

    async def call(
        self,
        messages: list[dict[str, Any]],
        *,
        session: str | None = None,
        subagent: str | None = None,
        parent: str | None = None,
        tools: list[dict[str, Any]] = TOOLS,
        stop: str = "end_turn",
        pause: float = DISTINCT_START_SECONDS,
        model: str = "claude-opus-5-6",
        tokens: int = 1000,
        route: str = "/v1/messages",
    ) -> None:
        names = {
            "x-claude-code-session-id": session,
            "x-claude-code-agent-id": subagent,
            "x-claude-code-parent-agent-id": parent,
        }
        self.sent += 1
        body = {
            "messages": messages,
            "tools": tools,
            "metadata": {"stop": stop, "pause": pause, "model": model, "input": tokens},
        }
        async with self._agent.post(
            f"{self._gateway.url}/claude{route}",
            json=body,
            headers={name: value for name, value in names.items() if value is not None},
        ) as response:
            await response.read()

    async def sessions(self) -> list[dict[str, Any]]:
        await self._gateway.rows(
            "SELECT id FROM calls WHERE outcome != 'in_progress' AND grouping_pending = 0",
            self.sent,
        )
        found = self._gateway.query("SELECT id FROM sessions ORDER BY started_at, id")
        return [await self.show(row["id"]) for row in found]

    async def show(self, id_prefix: str) -> dict[str, Any]:
        result = await self._gateway.show(id_prefix)
        assert (result.returncode, result.stderr) == (0, "")
        return json.loads(result.stdout)


def outline(session: dict[str, Any]) -> list[tuple[str | None, int]]:
    return [(turn["user_text"], turn["call_count"]) for turn in session["turns"]]
