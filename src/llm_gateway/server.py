import asyncio
import signal

from aiohttp import web

from llm_gateway.agents.registry import Destinations
from llm_gateway.api.app import create_api
from llm_gateway.api.events import EventHub
from llm_gateway.api.reports import Billing
from llm_gateway.api.token import ApiToken
from llm_gateway.config import Config, Paths
from llm_gateway.pricing.rates_file import RatesFile
from llm_gateway.proxy.app import HEADER_LIMIT_BYTES, create_app
from llm_gateway.recording.cleanup import ContentCleanup
from llm_gateway.recording.recorder import Recorder

SHUTDOWN_SECONDS = 10
TIMES_AIOHTTP_WAITS_ITS_TIMEOUT = 2


async def serve(port: int, config: Config, paths: Paths, token: ApiToken) -> None:
    events = EventHub()
    recorder = Recorder(
        paths.database,
        RatesFile(paths.rates_file),
        ContentCleanup(paths.config_file),
        announce=events.publish,
    )
    billing = Billing(config.subscriptions, config.metered_agents)
    api = create_api(paths.database, token, billing, events)
    runner = web.AppRunner(
        create_app(port, Destinations(config.upstreams, paths.connections), recorder, api),
        access_log=None,
        auto_decompress=False,
        handler_cancellation=True,
        max_field_size=HEADER_LIMIT_BYTES,
        max_line_size=HEADER_LIMIT_BYTES,
        shutdown_timeout=SHUTDOWN_SECONDS / TIMES_AIOHTTP_WAITS_ITS_TIMEOUT,
    )
    stop = asyncio.Event()
    for signal_number in (signal.SIGTERM, signal.SIGINT):
        asyncio.get_running_loop().add_signal_handler(signal_number, stop.set)

    await runner.setup()
    try:
        await web.TCPSite(runner, "127.0.0.1", port).start()
        recorder.start()
        await stop.wait()
    finally:
        await runner.cleanup()
    recorder.stop()
