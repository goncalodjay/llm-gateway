from pathlib import Path

import aiohttp
import pytest
from aiohttp import web

from tests.support.gateway import Gateway
from tests.support.provider import FakeProvider, message_events, streams


@pytest.fixture
async def provider():
    provider = FakeProvider(respond=streams(*message_events("Hola")))
    app = web.Application(client_max_size=0)
    app.router.add_route("*", "/{path:.*}", provider.handle)
    runner = web.AppRunner(app, handler_cancellation=True, auto_decompress=False)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    provider.url = f"http://127.0.0.1:{runner.addresses[0][1]}"
    yield provider
    await runner.cleanup()


@pytest.fixture
async def gateway(tmp_path: Path, provider: FakeProvider):
    gateway = Gateway(tmp_path, provider.url)
    await gateway.start()
    yield gateway
    if gateway.process is not None:
        await gateway.stop()


@pytest.fixture
async def agent():
    async with aiohttp.ClientSession(auto_decompress=False) as session:
        yield session
