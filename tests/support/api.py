import asyncio
import json
from contextlib import closing
from datetime import date, datetime, timedelta
from typing import Any

from llm_gateway.formats.breakdown import Breakdown, Tokens
from llm_gateway.pricing.cost import Cost
from llm_gateway.recording.call import Call
from llm_gateway.recording.content import split_json
from llm_gateway.sessions.context import CallContext, UserMessage
from llm_gateway.storage.database import Database
from tests.support.gateway import Gateway

USD = 10**12


def noon(days_ago: int) -> int:
    day = date.today() - timedelta(days=days_ago)
    return int(datetime(day.year, day.month, day.day, 12).timestamp() * 1000)


class Api:
    def __init__(self, gateway: Gateway, client) -> None:
        self.gateway = gateway
        self.client = client

    @property
    def headers(self) -> dict[str, str]:
        token = (self.gateway.state / "api-token").read_text().strip()
        return {"Authorization": f"Bearer {token}"}

    async def get(self, path: str, **query: str) -> Any:
        status, body = await self.answer(path, **query)
        assert status == 200, body
        return body

    async def answer(self, path: str, **query: str) -> tuple[int, Any]:
        for _ in range(100):
            async with self.client.get(
                f"{self.gateway.url}/api/v1{path}", params=query, headers=self.headers
            ) as response:
                body = json.loads(await response.read())
                if response.status != 503:
                    break
            await asyncio.sleep(0.05)
        return response.status, body


def save_call(
    database: Database,
    started_at: int,
    cost: int | None = None,
    *,
    agent: str = "claude",
    session: str | None = None,
    outcome: str = "ok",
    duration: int = 1000,
    model: str = "claude-opus-5-6",
    request: Any = None,
    response: Any = None,
    text: str | None = None,
    kind: str = "inference",
    project: str | None = None,
) -> str:
    call = Call(agent, kind, "POST", "/v1/messages", [], started_at=started_at, outcome=outcome)
    call.duration_ms, call.first_token_ms, call.interpreted = duration, duration // 10, True
    call.breakdown = Breakdown(
        recognized=True, response_model=model, tokens=Tokens(input_tokens=10, output_tokens=5)
    )
    call.cost = Cost(missing="no_rate") if cost is None else Cost(picousd=cost)
    bodies = {"request": request, "response": response}
    database.save_finished(
        call, {side: split_json(body) for side, body in bodies.items() if body is not None}
    )
    message = UserMessage(text or f"consulta {started_at}", 0)
    context = CallContext(
        session=session,
        project=project,
        user_message=message,
        history=(call.id,),
        has_agent_tools=True,
    )
    database.save_group(call.id, context)
    return call.id


def opened(gateway: Gateway):
    gateway.data.mkdir(parents=True, exist_ok=True)
    return closing(Database(gateway.database_file))
