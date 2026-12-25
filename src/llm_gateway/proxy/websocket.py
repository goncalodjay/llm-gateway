import asyncio
from dataclasses import dataclass
from http import HTTPStatus

import aiohttp
from aiohttp import ClientWSTimeout, WSCloseCode, WSMsgType, web
from multidict import CIMultiDictProxy
from yarl import URL

from llm_gateway.proxy.headers import handshake_request_headers, handshake_response_headers
from llm_gateway.proxy.response_calls import ResponseCalls, Sender

CLOSE_SECONDS = 2
RESTARTING = b"llm-gateway se esta reiniciando"

type Socket = web.WebSocketResponse[bool] | aiohttp.ClientWebSocketResponse[bool]


class HandshakeRefused(Exception):
    def __init__(self, response: aiohttp.ClientResponse, body: bytes) -> None:
        self.status = response.status
        self.reason = response.reason
        self.headers = response.headers
        self.body = body


@dataclass(frozen=True)
class _Closing:
    code: int
    reason: bytes = b""


def is_websocket(request: web.Request) -> bool:
    upgrade = request.headers.get("Upgrade", "").strip().lower()
    return request.method == "GET" and upgrade == "websocket"


def new_handshake_session(
    connections: aiohttp.BaseConnector, **options: object
) -> aiohttp.ClientSession:
    trace = aiohttp.TraceConfig()
    trace.on_request_redirect.append(_stop_if_refused)
    trace.on_request_end.append(_stop_if_refused)
    return aiohttp.ClientSession(
        connector=connections, connector_owner=False, trace_configs=[trace], **options
    )


async def _stop_if_refused(
    session: aiohttp.ClientSession, context: object, finished: aiohttp.TraceRequestEndParams
) -> None:
    if finished.response.status != HTTPStatus.SWITCHING_PROTOCOLS:
        raise HandshakeRefused(finished.response, await finished.response.read())


async def connect(
    session: aiohttp.ClientSession, url: URL, headers: CIMultiDictProxy[str]
) -> aiohttp.ClientWebSocketResponse[bool]:
    return await session.ws_connect(
        url,
        headers=handshake_request_headers(headers),
        protocols=_protocols(headers),
        max_msg_size=0,
        decode_text=False,
        timeout=ClientWSTimeout(ws_close=CLOSE_SECONDS),
    )


def handshake_headers(
    provider: aiohttp.ClientWebSocketResponse[bool],
) -> CIMultiDictProxy[str]:
    return provider._response.headers


class WebSocketRelay:
    def __init__(self, provider: aiohttp.ClientWebSocketResponse[bool]) -> None:
        self._provider = provider
        self._agent = web.WebSocketResponse(
            protocols=(provider.protocol,) if provider.protocol else (),
            max_msg_size=0,
            decode_text=False,
            compress=False,
            timeout=CLOSE_SECONDS,
        )

    async def run(
        self,
        request: web.Request,
        provider_headers: CIMultiDictProxy[str],
        calls: ResponseCalls | None,
    ) -> web.WebSocketResponse[bool]:
        self._agent.headers.extend(handshake_response_headers(provider_headers))
        directions: list[asyncio.Task[_Closing | None]] = []
        try:
            await self._agent.prepare(request)
            directions = [
                asyncio.create_task(_pass_messages(self._agent, self._provider, "agent", calls)),
                asyncio.create_task(_pass_messages(self._provider, self._agent, "provider", calls)),
            ]
            finished, _ = await asyncio.wait(directions, return_when=asyncio.FIRST_COMPLETED)
            if not await self._close_other_side(directions, finished) and request.transport:
                request.transport.close()
        finally:
            farewell = _Closing(WSCloseCode.GOING_AWAY)
            if directions and directions[0].done():
                farewell = _result(directions[0]) or farewell
            for direction in directions:
                direction.cancel()
            await asyncio.gather(*directions, return_exceptions=True)
            await self._provider.close(code=farewell.code, message=farewell.reason)
        return self._agent

    async def close_for_restart(self) -> None:
        await asyncio.gather(
            self._agent.close(code=WSCloseCode.GOING_AWAY, message=RESTARTING),
            self._provider.close(code=WSCloseCode.GOING_AWAY),
            return_exceptions=True,
        )

    async def _close_other_side(
        self,
        directions: list[asyncio.Task[_Closing | None]],
        finished: set[asyncio.Task[_Closing | None]],
    ) -> bool:
        from_agent, from_provider = directions
        source, target = from_agent, self._provider
        if from_provider in finished:
            source, target = from_provider, self._agent
        closing = _result(source)
        if closing is None:
            return False
        await target.close(code=closing.code, message=closing.reason)
        return True


def _result(direction: asyncio.Task[_Closing | None]) -> _Closing | None:
    failed = direction.cancelled() or direction.exception() is not None
    return None if failed else direction.result()


async def _pass_messages(
    source: Socket, target: Socket, sender: Sender, calls: ResponseCalls | None
) -> _Closing | None:
    while True:
        message = await source.receive()
        if message.type is WSMsgType.CLOSE:
            if message.data == WSCloseCode.ABNORMAL_CLOSURE:
                return None
            return _Closing(message.data or WSCloseCode.OK, (message.extra or "").encode())
        if message.type not in (WSMsgType.TEXT, WSMsgType.BINARY):
            return None
        if calls is not None and message.type is WSMsgType.TEXT:
            calls.note(sender, message.data)
        await target.send_frame(message.data, message.type)
        if calls is not None:
            calls.record_noted()


def _protocols(headers: CIMultiDictProxy[str]) -> list[str]:
    offered = headers.getall("Sec-WebSocket-Protocol", ())
    return [name.strip() for value in offered for name in value.split(",") if name.strip()]
