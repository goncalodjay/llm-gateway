import asyncio
import contextlib
import json
import socket
from collections.abc import Callable, Iterator

from aiohttp import web

from llm_gateway.recording.recorder import Notice

HEARTBEAT_SECONDS = 15
HEARTBEAT = b": heartbeat\n\n"
MOST_WAITING_EVENTS = 1000
SEND_BUFFER_BYTES = 16 * 1024

type _Queue = asyncio.Queue[bytes | None]


class EventHub:
    def __init__(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._clients: dict[_Queue, Callable[[], None]] = {}

    def publish(self, notice: Notice, call_id: str) -> None:
        message = f"event: {notice}\ndata: {json.dumps({'call_id': call_id})}\n\n".encode()
        with contextlib.suppress(RuntimeError):
            self._loop.call_soon_threadsafe(self._deliver, message)

    @contextlib.contextmanager
    def client(self, disconnect: Callable[[], None]) -> Iterator[_Queue]:
        waiting: _Queue = asyncio.Queue()
        self._clients[waiting] = disconnect
        try:
            yield waiting
        finally:
            self._clients.pop(waiting, None)

    def close(self) -> None:
        for waiting in self._clients:
            waiting.put_nowait(None)

    def _deliver(self, message: bytes) -> None:
        for waiting, disconnect in list(self._clients.items()):
            if waiting.qsize() < MOST_WAITING_EVENTS:
                waiting.put_nowait(message)
            else:
                del self._clients[waiting]
                disconnect()


async def stream_events(request: web.Request, hub: EventHub) -> web.StreamResponse:
    def disconnect() -> None:
        if request.transport is not None:
            request.transport.abort()

    response = web.StreamResponse(
        headers={"Content-Type": "text/event-stream", "Cache-Control": "no-store"}
    )
    with hub.client(disconnect) as waiting:
        _keep_little_outside_the_queue(request)
        await response.prepare(request)
        while (message := await _next_message(waiting)) is not None:
            await response.write(message)
    return response


def _keep_little_outside_the_queue(request: web.Request) -> None:
    connection = request.get_extra_info("socket")
    if connection is not None:
        connection.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, SEND_BUFFER_BYTES)


async def _next_message(waiting: _Queue) -> bytes | None:
    try:
        async with asyncio.timeout(HEARTBEAT_SECONDS):
            return await waiting.get()
    except TimeoutError:
        return HEARTBEAT
