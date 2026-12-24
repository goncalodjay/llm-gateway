import asyncio

import aiohttp
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from tests.support.gateway import Gateway
from tests.support.provider import FakeProvider, streams

pytestmark = pytest.mark.property


def test_the_agent_receives_exactly_the_bytes_of_the_provider(tmp_path):
    with asyncio.Runner() as runner:
        provider = FakeProvider()
        running = provider.running()
        runner.run(running.__aenter__())
        gateway = Gateway(tmp_path, provider.url)
        runner.run(gateway.start())

        async def receive(chunks: list[bytes]) -> bytes:
            provider.respond = streams(*chunks)
            async with (
                aiohttp.ClientSession(auto_decompress=False) as agent,
                agent.post(gateway.url + "/claude/v1/messages", data=b"{}") as response,
            ):
                return await response.read()

        @settings(max_examples=300, deadline=None)
        @given(st.lists(st.binary(min_size=1, max_size=3000), max_size=15))
        def bytes_are_identical(chunks):
            assert runner.run(receive(chunks)) == b"".join(chunks)

        try:
            bytes_are_identical()
        finally:
            runner.run(gateway.stop())
            runner.run(running.__aexit__(None, None, None))
