import asyncio
import json

import aiohttp
import pytest
from aiohttp import WSMsgType

from llm_gateway.agents.registry import Destinations
from llm_gateway.config import DEFAULT_UPSTREAMS
from tests.support.codex import connection, create, created, websocket
from tests.support.provider import answers


async def test_messages_of_any_size_pass_unchanged_and_in_order(gateway, provider, agent):
    sent = ["no es json", "ñ" * (5 * 2**20), '{"type": "desconocido"}', b"\x00\xff", "último"]

    async def echo(socket):
        async for message in socket:
            send = socket.send_str if message.type is WSMsgType.TEXT else socket.send_bytes
            await send(message.data)

    provider.respond = websocket(echo, **{"x-codex-turn-state": "abc"})
    async with connection(agent, gateway, Authorization="Bearer k") as socket:
        for message in sent:
            await (socket.send_str if isinstance(message, str) else socket.send_bytes)(message)
        received = [(await asyncio.wait_for(socket.receive(), 20)).data for _ in sent]
        assert received == sent
        assert socket._response.headers["x-codex-turn-state"] == "abc"
    assert provider.received[0].headers["authorization"] == "Bearer k"
    assert provider.received[0].path == "/responses"


@pytest.mark.parametrize("status", [401, 426, 429])
async def test_a_refused_connection_gives_the_agent_the_answer_of_the_provider(
    gateway, provider, agent, status
):
    body = json.dumps({"error": {"message": "no", "resets_in_seconds": 9}}).encode()
    provider.respond = answers(status, body, {"x-codex-primary-used-percent": "100"})
    async with agent.get(
        f"{gateway.url}/codex/responses",
        headers={
            "Connection": "Upgrade",
            "Upgrade": "websocket",
            "Sec-WebSocket-Version": "13",
            "Sec-WebSocket-Key": "dGhlIHNhbXBsZSBub25jZQ==",
        },
    ) as response:
        assert response.status == status
        assert await response.read() == body
        assert response.headers["x-codex-primary-used-percent"] == "100"
    [call] = await gateway.wait_for_ended_calls()
    assert (call["kind"], call["status"], call["outcome"]) == (
        "auxiliary",
        status,
        "provider_error",
    )


async def test_closing_reaches_the_other_side(gateway, provider, agent):
    async def close_with_reason(socket):
        await socket.receive()
        await socket.close(code=4001, message="límite".encode())

    provider.respond = websocket(close_with_reason)
    async with connection(agent, gateway) as socket:
        await socket.send_str("{}")
        closing = await asyncio.wait_for(socket.receive(), 5)
        assert (closing.type, closing.data, closing.extra) == (WSMsgType.CLOSE, 4001, "límite")

    seen = asyncio.Queue()

    async def wait_for_the_end(socket):
        message = await socket.receive()
        while message.type is WSMsgType.TEXT:
            message = await socket.receive()
        seen.put_nowait(message.data if message.type is WSMsgType.CLOSE else None)

    provider.respond = websocket(wait_for_the_end)
    async with connection(agent, gateway) as socket:
        await socket.close(code=4002)
    assert await asyncio.wait_for(seen.get(), 5) == 4002

    async with aiohttp.ClientSession() as dropped, connection(dropped, gateway) as socket:
        await socket.send_json(create())
        socket._response.connection.transport.abort()
        await asyncio.wait_for(seen.get(), 5)
    [call] = await gateway.wait_for_ended_calls()
    assert call["outcome"] == "incomplete"


async def test_restarting_the_gateway_tells_the_agent_to_reconnect(gateway, provider, agent):
    async def never_finish(socket):
        await socket.receive()
        await socket.send_json(created("r1"))
        await socket.receive()

    provider.respond = websocket(never_finish)
    async with connection(agent, gateway) as socket:
        await socket.send_json(create())
        await asyncio.wait_for(socket.receive(), 5)
        stopping = asyncio.create_task(gateway.stop())
        closing = await asyncio.wait_for(socket.receive(), 5)
        assert (closing.type, closing.data) == (WSMsgType.CLOSE, 1001)
        assert await asyncio.wait_for(stopping, 8) == 0
    [call] = gateway.query("SELECT outcome FROM calls")
    assert call["outcome"] == "incomplete"


def test_the_login_decides_the_destination_unless_the_user_chose_one(tmp_path):
    destinations = Destinations(DEFAULT_UPSTREAMS, tmp_path / "connections.json")
    login = {"chatgpt-account-id": "a"}
    assert destinations.of("codex", login) == "https://chatgpt.com/backend-api/codex"
    assert destinations.of("codex", {}) == "https://api.openai.com/v1"
    chosen = Destinations({"codex": "https://empresa.example"}, tmp_path / "connections.json")
    assert chosen.of("codex", login) == "https://empresa.example"
