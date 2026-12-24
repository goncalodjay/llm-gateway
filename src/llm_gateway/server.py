import asyncio
import signal

from aiohttp import web

from llm_gateway.agents.registry import Destinations
from llm_gateway.config import Paths
from llm_gateway.pricing.rates_file import RatesFile
from llm_gateway.proxy.app import HEADER_LIMIT_BYTES, create_app
from llm_gateway.recording.recorder import Recorder

SHUTDOWN_SECONDS = 10
TIMES_AIOHTTP_WAITS_ITS_TIMEOUT = 2


async def serve(port: int, upstreams: dict[str, str], paths: Paths) -> None:
    recorder = Recorder(paths.database, RatesFile(paths.rates_file))
    runner = web.AppRunner(
        create_app(port, Destinations(upstreams, paths.connections), recorder),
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
