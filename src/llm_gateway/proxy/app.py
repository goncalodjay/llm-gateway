import contextlib
import time
from collections.abc import AsyncIterator
from importlib.metadata import version

import aiohttp
from aiohttp import web
from multidict import CIMultiDict
from yarl import URL

from llm_gateway.agents.registry import Destinations, UnknownDestination
from llm_gateway.api.errors import ApiError
from llm_gateway.proxy.headers import request_headers, response_headers
from llm_gateway.recording.call import Arrival, Call, UnredactedExchange
from llm_gateway.recording.recorder import Recorder
from llm_gateway.recording.secrets import redact_headers, redact_path

CONNECT_SECONDS = 30
HEADER_LIMIT_BYTES = 256 * 1024
API_PREFIX = "/api/v1"
LOCAL_ONLY = "solo se admiten llamadas locales"
UNREACHABLE = "llm-gateway: no se pudo contactar con el proveedor"
UNKNOWN_DESTINATION = "llm-gateway: no se pudo leer a qué proveedor enviar la llamada; mira el log"
INFERENCE_ROUTES = {"claude": "/v1/messages"}
HEADERS_AIOHTTP_WOULD_ADD = ("User-Agent", "Accept", "Accept-Encoding", "Content-Type")

_DESTINATIONS = web.AppKey("destinations", Destinations)
_RECORDER = web.AppKey("recorder", Recorder)
_SESSION = web.AppKey("session", aiohttp.ClientSession)


def create_app(
    port: int, destinations: Destinations, recorder: Recorder, api: web.Application
) -> web.Application:
    app = web.Application(middlewares=[_only_local_hosts(port)], client_max_size=0)
    app[_DESTINATIONS] = destinations
    app[_RECORDER] = recorder
    app.cleanup_ctx.append(_client_session)
    app.on_response_prepare.append(_drop_added_headers)
    app.router.add_get("/healthz", _health)
    app.add_subapp(API_PREFIX, api)
    app.router.add_route("*", "/{agent}", _forward)
    app.router.add_route("*", "/{agent}/{route:.*}", _forward)
    return app


def _only_local_hosts(port: int):
    allowed = {f"127.0.0.1:{port}", f"localhost:{port}"}

    @web.middleware
    async def middleware(request: web.Request, handler) -> web.StreamResponse:
        if request.headers.get("Host", "").lower() not in allowed or _sent_by_a_website(request):
            if request.path.startswith(API_PREFIX):
                return ApiError(403, "forbidden", LOCAL_ONLY).response()
            return _error(403, "permission_error", f"llm-gateway: {LOCAL_ONLY}")
        return await handler(request)

    return middleware


def _sent_by_a_website(request: web.Request) -> bool:
    fetch_site = request.headers.get("Sec-Fetch-Site", "none").lower()
    return "Origin" in request.headers or fetch_site != "none"


@contextlib.asynccontextmanager
async def _client_session(app: web.Application) -> AsyncIterator[None]:
    async with aiohttp.ClientSession(
        auto_decompress=False,
        connector=aiohttp.TCPConnector(limit=0),
        cookie_jar=aiohttp.DummyCookieJar(),
        max_field_size=HEADER_LIMIT_BYTES,
        max_line_size=HEADER_LIMIT_BYTES,
        skip_auto_headers=HEADERS_AIOHTTP_WOULD_ADD,
        timeout=aiohttp.ClientTimeout(total=None, sock_connect=CONNECT_SECONDS, sock_read=None),
    ) as session:
        session._retry_connection = False
        app[_SESSION] = session
        yield


async def _health(request: web.Request) -> web.Response:
    return web.json_response({"status": "ok", "version": version("llm-gateway")})


class _ProviderResponse(web.StreamResponse):
    def __init__(self, status: int, reason: str | None, headers: CIMultiDict[str]) -> None:
        super().__init__(status=status, reason=reason, headers=headers)
        self.provider_headers = headers


async def _drop_added_headers(request: web.Request, response: web.StreamResponse) -> None:
    if isinstance(response, _ProviderResponse):
        for name in ("Server", "Date", "Content-Type"):
            if name not in response.provider_headers:
                response.headers.popall(name, None)


async def _forward(request: web.Request) -> web.StreamResponse:
    agent = request.match_info["agent"]
    try:
        upstream = request.app[_DESTINATIONS].of(agent)
    except UnknownDestination:
        return _error(502, "api_error", UNKNOWN_DESTINATION)
    if upstream is None:
        return _error(404, "not_found_error", "llm-gateway: agente desconocido")

    if not request.raw_path.startswith(f"/{agent}"):
        return _error(400, "invalid_request_error", "llm-gateway: ruta no válida")

    route = request.raw_path.removeprefix(f"/{agent}")
    body = await request.read()
    call = Call(
        agent=agent,
        kind=_kind(agent, request.method, route),
        method=request.method,
        path=redact_path(route),
        request_headers=redact_headers(request.headers.items()),
    )
    recorder = request.app[_RECORDER]
    recorder.call_started(call)

    exchange = _Forwarding(request, call, body)
    try:
        return await exchange.run(request.app[_SESSION], URL(upstream + route, encoded=True))
    finally:
        recorder.call_ended(exchange.finish())


def _kind(agent: str, method: str, route: str):
    is_inference = method == "POST" and route.partition("?")[0] == INFERENCE_ROUTES[agent]
    return "inference" if is_inference else "auxiliary"


class _Forwarding:
    def __init__(self, request: web.Request, call: Call, body: bytes) -> None:
        self._request = request
        self._call = call
        self._body = body
        self._received = bytearray()
        self._arrivals: list[Arrival] = []
        self._response_headers: list[tuple[str, str]] = []
        self._ended = "interrupted"
        self._start = time.monotonic()

    async def run(self, session: aiohttp.ClientSession, url: URL) -> web.StreamResponse:
        try:
            provider = await session.request(
                self._request.method,
                url,
                headers=request_headers(self._request.headers),
                data=self._body or None,
                allow_redirects=False,
            )
        except (aiohttp.ClientError, TimeoutError, ValueError):
            self._ended = "unreachable"
            return _error(502, "api_error", UNREACHABLE)
        try:
            return await self._relay(provider)
        finally:
            provider.close()

    async def _relay(self, provider: aiohttp.ClientResponse) -> web.StreamResponse:
        self._call.status = provider.status
        self._response_headers = list(provider.headers.items())
        headers = response_headers(provider.headers)
        response = _ProviderResponse(provider.status, provider.reason, headers)
        await response.prepare(self._request)
        try:
            async for chunk in provider.content.iter_any():
                self._received += chunk
                self._arrivals.append(Arrival(self._elapsed_ms(), len(self._received)))
                await response.write(chunk)
        except aiohttp.ClientPayloadError, aiohttp.ClientConnectionError, ConnectionError:
            self._cut_agent_connection()
            return response
        await response.write_eof()
        self._ended = "complete"
        return response

    def _cut_agent_connection(self) -> None:
        if self._request.transport is not None:
            self._request.transport.close()

    def finish(self) -> UnredactedExchange:
        self._call.duration_ms = self._elapsed_ms()
        if self._arrivals:
            self._call.first_byte_ms = self._arrivals[0].elapsed_ms
        return UnredactedExchange(
            call=self._call,
            request_headers=list(self._request.headers.items()),
            request_body=self._body,
            response_headers=self._response_headers,
            response_body=bytes(self._received),
            ended=self._ended,
            arrivals=self._arrivals,
        )

    def _elapsed_ms(self) -> int:
        return round((time.monotonic() - self._start) * 1000)


def _error(status: int, kind: str, message: str) -> web.Response:
    return web.json_response(
        {"type": "error", "error": {"type": kind, "message": message}}, status=status
    )
