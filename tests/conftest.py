from pathlib import Path

import aiohttp
import pytest

from tests.support.gateway import Gateway
from tests.support.provider import FakeProvider, message_events, streams


@pytest.fixture
async def provider():
    provider = FakeProvider(respond=streams(*message_events("Hola")))
    async with provider.running():
        yield provider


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
