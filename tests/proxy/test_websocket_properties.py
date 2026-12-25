import asyncio
import json

import aiohttp
import pytest
from aiohttp import WSMsgType, web
from hypothesis import given, settings
from hypothesis import strategies as st

from tests.support.codex import connection, create, created, delta, websocket
from tests.support.gateway import Gateway
from tests.support.provider import FakeProvider

pytestmark = pytest.mark.property

known = st.sampled_from([create(), created("r1"), delta("hola")]).map(json.dumps)
texts = st.text(st.characters(exclude_categories=["Cs"]), max_size=300)
large = st.integers(60_000, 200_000).map(lambda size: "ñ" * size)
messages = st.lists(texts | known | large | st.binary(max_size=300), max_size=15)

type AnySocket = web.WebSocketResponse | aiohttp.ClientWebSocketResponse


async def exchange(socket: AnySocket, sent: list[str | bytes], expected: int) -> list[str | bytes]:
    async def send() -> None:
        for message in sent:
            await (socket.send_str if isinstance(message, str) else socket.send_bytes)(message)

    async def receive() -> list[str | bytes]:
        received = [await socket.receive() for _ in range(expected)]
        assert all(item.type in (WSMsgType.TEXT, WSMsgType.BINARY) for item in received)
        return [item.data for item in received]

    _, received = await asyncio.wait_for(asyncio.gather(send(), receive()), 20)
    return received


def test_messages_reach_the_other_end_in_order_and_unchanged(tmp_path):
    with asyncio.Runner() as runner:
        provider = FakeProvider()
        running = provider.running()
        runner.run(running.__aenter__())
        gateway = Gateway(tmp_path, provider.url)
        runner.run(gateway.start())

        async def both_ways(from_agent, from_provider):
            at_the_provider = asyncio.get_running_loop().create_future()

            async def talk(socket):
                at_the_provider.set_result(await exchange(socket, from_provider, len(from_agent)))
                await socket.receive()

            provider.respond = websocket(talk)
            async with aiohttp.ClientSession() as agent, connection(agent, gateway) as socket:
                at_the_agent = await exchange(socket, from_agent, len(from_provider))
                return await asyncio.wait_for(at_the_provider, 20), at_the_agent

        @settings(max_examples=300, deadline=None)
        @given(from_agent=messages, from_provider=messages)
        def nothing_changes(from_agent, from_provider):
            received = runner.run(both_ways(from_agent, from_provider))
            assert received == (from_agent, from_provider)

        try:
            nothing_changes()
        finally:
            runner.run(gateway.stop())
            runner.run(running.__aexit__(None, None, None))
