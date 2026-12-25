import asyncio
import contextlib
import json
import logging
import sqlite3
from collections.abc import AsyncIterator, Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from aiohttp import web

from llm_gateway.api import reports
from llm_gateway.api.errors import ApiError
from llm_gateway.api.events import EventHub, stream_events
from llm_gateway.api.reports import Billing
from llm_gateway.api.token import ApiToken
from llm_gateway.storage.database import DamagedContent, NewerDatabase, OutdatedDatabase
from llm_gateway.storage.reading import ReadingDatabase

SIMULTANEOUS_READS = 4

log = logging.getLogger(__name__)

type Report = Callable[[ReadingDatabase, web.Request], Any]


def create_api(
    database_file: Path, token: ApiToken, billing: Billing, events: EventHub
) -> web.Application:
    readers = ThreadPoolExecutor(SIMULTANEOUS_READS, thread_name_prefix="api")
    app = web.Application(middlewares=[_only_with(token), _errors_as_json])

    async def close(app: web.Application) -> AsyncIterator[None]:
        yield
        readers.shutdown(wait=False, cancel_futures=True)

    async def end_streams(app: web.Application) -> None:
        events.close()

    app.cleanup_ctx.append(contextlib.asynccontextmanager(close))
    app.on_shutdown.append(end_streams)

    def add(path: str, report: Report) -> None:
        def answer(request: web.Request) -> bytes:
            with contextlib.closing(ReadingDatabase(database_file)) as database:
                return json.dumps(report(database, request)).encode()

        async def handle(request: web.Request) -> web.Response:
            loop = asyncio.get_running_loop()
            body = await loop.run_in_executor(readers, answer, request)
            return web.Response(body=body, content_type="application/json")

        app.router.add_get(path, handle, allow_head=False)

    async def handle_events(request: web.Request) -> web.StreamResponse:
        return await stream_events(request, events)

    add("/summary", lambda db, request: reports.summary(db, billing, request.query))
    add(
        "/agents/{agent}",
        lambda db, request: reports.agent_detail(db, request.match_info, request.query),
    )
    add("/sessions", lambda db, request: reports.sessions(db, request.query))
    add(
        "/sessions/{id}",
        lambda db, request: reports.session(db, request.match_info, request.query),
    )
    add("/turns/{id}", lambda db, request: reports.turn(db, request.match_info))
    add("/calls/{id}", lambda db, request: reports.call(db, request.match_info))
    add("/calls/{id}/parts/{part}", lambda db, request: reports.part(db, request.match_info))
    add("/search", lambda db, request: reports.search(db, request.query))
    app.router.add_get("/events", handle_events, allow_head=False)
    return app


def _only_with(token: ApiToken):
    @web.middleware
    async def middleware(request: web.Request, handler) -> web.StreamResponse:
        if not token.authorizes(request.headers.get("Authorization", "")):
            return ApiError(401, "unauthorized", "Falta el token o no es válido").response()
        return await handler(request)

    return middleware


@web.middleware
async def _errors_as_json(request: web.Request, handler) -> web.StreamResponse:
    try:
        return await handler(request)
    except ApiError as error:
        return error.response()
    except web.HTTPMethodNotAllowed as error:
        response = ApiError(405, "method_not_allowed", "Solo se admite GET").response()
        response.headers["Allow"] = error.headers["Allow"]
        return response
    except web.HTTPNotFound:
        return ApiError(404, "not_found", "No existe esa ruta").response()
    except DamagedContent:
        return ApiError(500, "damaged_content", "El contenido guardado está dañado").response()
    except (sqlite3.Error, OutdatedDatabase, NewerDatabase) as error:
        reason = getattr(error, "sqlite_errorname", type(error).__name__)
        log.error("La API no pudo leer la base: %s", reason)
        return ApiError(503, "database_unavailable", "No se pudo leer la base").response()
