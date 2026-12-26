import contextlib
import logging
import queue
import sqlite3
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal

from llm_gateway.context import read_context
from llm_gateway.formats.breakdown import Breakdown
from llm_gateway.formats.protocols import protocol_of
from llm_gateway.pricing.cost import Cost, cost_of
from llm_gateway.pricing.rates_file import RatesFile
from llm_gateway.recording.call import Call, Gap, Headers, UnredactedExchange
from llm_gateway.recording.cleanup import ContentCleanup
from llm_gateway.recording.content import StoredBody
from llm_gateway.recording.interpret import (
    break_down_saved,
    complete_call,
    outcome_of,
)
from llm_gateway.recording.secrets import redact_headers
from llm_gateway.sessions.context import context_of
from llm_gateway.storage.database import Database

QUEUE_LIMIT_BYTES = 256 * 1024 * 1024
RETRY_SECONDS = 1
PREVIOUS_CALLS_BATCH = 10

type Notice = Literal["call.started", "call.finished", "recording.gap"]

log = logging.getLogger(__name__)


class Recorder:
    def __init__(
        self,
        database_file: Path,
        rates: RatesFile,
        cleanup: ContentCleanup,
        queue_limit: int = QUEUE_LIMIT_BYTES,
        announce: Callable[[Notice, str], None] = lambda notice, call_id: None,
    ) -> None:
        self._file = database_file
        self._rates = rates
        self._cleanup = cleanup
        self._queue_limit = queue_limit
        self._announce = announce
        self._queue: queue.SimpleQueue[Call | UnredactedExchange | Gap | None] = queue.SimpleQueue()
        self._queued_bytes = 0
        self._size_lock = threading.Lock()
        self._database: Database | None = None
        self._recovered_previous_run = False
        self._previous_calls_pending = True
        self._search_pending = True
        self._gaps: list[Gap] = []
        self._failing = False
        self._thread = threading.Thread(target=self._run, name="recorder", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._queue.put(None)
        self._thread.join()

    def call_started(self, call: Call) -> None:
        self._queue.put(call)

    def call_ended(self, exchange: UnredactedExchange) -> None:
        with self._size_lock:
            fits = self._queued_bytes + exchange.size <= self._queue_limit
            if fits:
                self._queued_bytes += exchange.size
        if fits:
            self._queue.put(exchange)
            return
        call = exchange.call
        call.outcome = outcome_of(exchange)
        _leave_without_breakdown(call)
        self._queue.put(call)
        self._queue.put(Gap(call.agent, "queue_full", call.id))

    def _run(self) -> None:
        self._attempt(self._load_rates)
        self._attempt(self._open_database)
        while True:
            try:
                item = self._queue.get(timeout=self._seconds_until_pending_work())
            except queue.Empty:
                self._do_pending_work()
                continue
            if item is None:
                break
            self._process(item)
            if self._gaps:
                self._attempt(self._save_gaps)
        if self._gaps and not self._attempt(self._save_gaps):
            log.error("Quedaron %d llamadas sin registrar y sin anotar", len(self._gaps))
        self._close_database()

    def _load_rates(self) -> None:
        self._rates.create_if_missing()
        self._rates.current()

    def _seconds_until_pending_work(self) -> float:
        something_pending = self._previous_calls_pending or self._search_pending
        if self._gaps or (something_pending and self._failing):
            return RETRY_SECONDS
        return 0 if something_pending else self._cleanup.seconds_until_due()

    def _do_pending_work(self) -> None:
        if self._gaps and not self._attempt(self._save_gaps):
            return
        if self._previous_calls_pending:
            self._attempt(self._break_down_previous_calls)
        elif self._search_pending:
            self._attempt(self._index_previous_calls)
        elif self._cleanup.seconds_until_due() == 0:
            self._advance_cleanup()

    def _advance_cleanup(self) -> None:
        try:
            self._cleanup.advance(self._open_database())
        except Exception as error:
            log.error("No se pudo limpiar el contenido caducado: %s", _safe_detail(error))
            self._cleanup.postpone()
            self._close_database()
            with contextlib.suppress(sqlite3.Error, OSError):
                self._open_database().save_cleanup(None, "error")

    def _break_down_previous_calls(self) -> None:
        database = self._open_database()
        pending = database.calls_without_breakdown(PREVIOUS_CALLS_BATCH)
        for call_id, was_interpreted, output_known in pending:
            try:
                breakdown = break_down_saved(
                    database.read_body(call_id, "request"),
                    database.read_body(call_id, "response"),
                    was_interpreted=was_interpreted,
                    output_known=output_known,
                )
            except sqlite3.Error:
                raise
            except Exception as error:
                log.error("No se pudo desglosar la llamada %s: %s", call_id, type(error).__name__)
                database.give_up_breakdown(call_id)
                continue
            database.save_breakdown(call_id, breakdown, cost_of(breakdown, self._rates.current()))
        self._previous_calls_pending = bool(pending) or self._group_previous_calls(database)

    def _group_previous_calls(self, database: Database) -> bool:
        pending = database.calls_without_group(PREVIOUS_CALLS_BATCH)
        for call_id, agent, path, headers in pending:
            self._group(
                database,
                call_id,
                agent,
                path,
                headers,
                lambda: read_context(database, call_id).request,
            )
        if pending:
            self._announce("call.finished", pending[-1][0])
        return bool(pending)

    def _index_previous_calls(self) -> None:
        database = self._open_database()
        pending = database.calls_without_search(PREVIOUS_CALLS_BATCH)
        for call_id in pending:
            self._index(database, call_id)
        self._search_pending = bool(pending)

    def _index(self, database: Database, call_id: str) -> None:
        try:
            database.index_call(call_id)
        except sqlite3.OperationalError:
            raise
        except Exception as error:
            log.error("No se podrá buscar en la llamada %s: %s", call_id, type(error).__name__)
            database.give_up_search(call_id)

    def _group(
        self,
        database: Database,
        call_id: str,
        agent: str,
        path: str,
        headers: Headers,
        read_request: Callable[[], Any],
    ) -> None:
        try:
            names = {name.lower(): value for name, value in headers}
            context = context_of(agent, names, protocol_of(path).read_conversation(read_request()))
            database.save_group(call_id, context)
        except sqlite3.OperationalError:
            raise
        except Exception as error:
            log.error("No se pudo agrupar la llamada %s: %s", call_id, type(error).__name__)
            database.give_up_group(call_id)
            self._gaps.append(Gap(agent, "grouping_error", call_id))

    def _process(self, item: Call | UnredactedExchange | Gap) -> None:
        if isinstance(item, Gap):
            self._gaps.append(item)
        elif isinstance(item, Call):
            saved = self._attempt(lambda: self._open_database().save_started(item))
            if item.outcome == "in_progress":
                if saved:
                    self._announce("call.started", item.id)
                return
            if saved:
                self._complete_saved(item, None)
            else:
                self._gaps.append(Gap(item.agent, "storage_error", item.id))
        else:
            self._process_exchange(item)

    def _process_exchange(self, exchange: UnredactedExchange) -> None:
        call = exchange.call
        bodies = {}
        request = None
        try:
            interpretation = complete_call(exchange)
            bodies = interpretation.bodies
            request = interpretation.request
            if interpretation.content_lost:
                self._gaps.append(Gap(call.agent, "interpretation_error", call.id))
        except Exception as error:
            log.error("No se pudo interpretar la llamada %s: %s", call.id, type(error).__name__)
            call.response_headers = redact_headers(exchange.response_headers)
            call.outcome = outcome_of(exchange)
            _leave_without_breakdown(call)
            self._gaps.append(Gap(call.agent, "interpretation_error", call.id))
        if self._attempt(lambda: self._save_with_cost(call, bodies)):
            self._complete_saved(call, request)
        else:
            self._gaps.append(Gap(call.agent, "storage_error", call.id))
        with self._size_lock:
            self._queued_bytes -= exchange.size

    def _complete_saved(self, call: Call, request: Any) -> None:
        self._group_ended(call, request)
        self._announce("call.finished", call.id)
        if self._previous_calls_pending or not self._attempt(
            lambda: self._index(self._open_database(), call.id)
        ):
            self._search_pending = True

    def _group_ended(self, call: Call, request: Any) -> None:
        if self._previous_calls_pending:
            return

        def group() -> None:
            database = self._open_database()
            continues_another = call.link.previous_response_id is not None
            self._group(
                database,
                call.id,
                call.agent,
                call.path,
                call.request_headers,
                lambda: read_context(database, call.id).request if continues_another else request,
            )

        if not self._attempt(group):
            self._previous_calls_pending = True

    def _save_with_cost(self, call: Call, bodies: dict[str, StoredBody]) -> None:
        if call.breakdown is not None:
            call.cost = cost_of(call.breakdown, self._rates.current())
        self._open_database().save_finished(call, bodies)

    def _save_gaps(self) -> None:
        self._open_database().save_gaps(self._gaps)
        for gap in self._gaps:
            self._announce("recording.gap", gap.call_id)
        self._gaps.clear()
        self._previous_calls_pending = True

    def _open_database(self) -> Database:
        if self._database is None:
            self._database = Database(self._file)
        if not self._recovered_previous_run:
            self._database.interrupt_unfinished_calls()
            self._recovered_previous_run = True
        return self._database

    def _close_database(self) -> None:
        if self._database is not None:
            self._database.close()
            self._database = None

    def _attempt(self, action) -> bool:
        try:
            action()
        except Exception as error:
            if not self._failing:
                log.error("El gateway no está registrando: %s", _safe_detail(error))
            self._failing = True
            self._close_database()
            return False
        if self._failing:
            log.warning("El gateway vuelve a registrar")
        self._failing = False
        return True


def _safe_detail(error: Exception) -> str:
    name = type(error).__name__
    return f"{name} {error}" if isinstance(error, (sqlite3.Error, OSError)) else name


def _leave_without_breakdown(call: Call) -> None:
    call.interpreted = False
    if call.kind == "inference":
        call.breakdown = Breakdown(recognized=False)
        call.cost = Cost(missing="unknown_tokens")
