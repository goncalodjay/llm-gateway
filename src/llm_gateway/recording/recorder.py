import logging
import queue
import sqlite3
import threading
from pathlib import Path

from llm_gateway.formats.breakdown import Breakdown
from llm_gateway.pricing.cost import Cost, cost_of
from llm_gateway.pricing.rates_file import RatesFile
from llm_gateway.recording.call import Call, UnredactedExchange, Gap
from llm_gateway.recording.content import StoredBody
from llm_gateway.recording.interpret import break_down_saved, complete_call, outcome_of
from llm_gateway.recording.secrets import redact_headers
from llm_gateway.storage.database import Database

QUEUE_LIMIT_BYTES = 256 * 1024 * 1024
RETRY_SECONDS = 1
PREVIOUS_CALLS_BATCH = 10

log = logging.getLogger(__name__)


class Recorder:
    def __init__(
        self, database_file: Path, rates: RatesFile, queue_limit: int = QUEUE_LIMIT_BYTES
    ) -> None:
        self._file = database_file
        self._rates = rates
        self._queue_limit = queue_limit
        self._queue: queue.SimpleQueue[Call | UnredactedExchange | Gap | None] = queue.SimpleQueue()
        self._queued_bytes = 0
        self._size_lock = threading.Lock()
        self._database: Database | None = None
        self._recovered_previous_run = False
        self._previous_calls_pending = True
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
        if self._database is not None:
            self._database.close()

    def _load_rates(self) -> None:
        self._rates.create_if_missing()
        self._rates.current()

    def _seconds_until_pending_work(self) -> float | None:
        if self._gaps or (self._previous_calls_pending and self._failing):
            return RETRY_SECONDS
        return 0 if self._previous_calls_pending else None

    def _do_pending_work(self) -> None:
        if self._gaps and not self._attempt(self._save_gaps):
            return
        if self._previous_calls_pending:
            self._attempt(self._break_down_previous_calls)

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
        self._previous_calls_pending = bool(pending)

    def _process(self, item: Call | UnredactedExchange | Gap) -> None:
        if isinstance(item, Gap):
            self._gaps.append(item)
        elif isinstance(item, Call):
            saved = self._attempt(lambda: self._open_database().save_started(item))
            if not saved and item.outcome != "in_progress":
                self._gaps.append(Gap(item.agent, "storage_error", item.id))
        else:
            self._process_exchange(item)

    def _process_exchange(self, exchange: UnredactedExchange) -> None:
        call = exchange.call
        bodies = {}
        try:
            interpretation = complete_call(exchange)
            bodies = interpretation.bodies
            if interpretation.content_lost:
                self._gaps.append(Gap(call.agent, "interpretation_error", call.id))
        except Exception as error:
            log.error("No se pudo interpretar la llamada %s: %s", call.id, type(error).__name__)
            call.response_headers = redact_headers(exchange.response_headers)
            call.outcome = outcome_of(exchange)
            _leave_without_breakdown(call)
            self._gaps.append(Gap(call.agent, "interpretation_error", call.id))
        if not self._attempt(lambda: self._save_with_cost(call, bodies)):
            self._gaps.append(Gap(call.agent, "storage_error", call.id))
        with self._size_lock:
            self._queued_bytes -= exchange.size

    def _save_with_cost(self, call: Call, bodies: dict[str, StoredBody]) -> None:
        if call.breakdown is not None:
            call.cost = cost_of(call.breakdown, self._rates.current())
        self._open_database().save_finished(call, bodies)

    def _save_gaps(self) -> None:
        self._open_database().save_gaps(self._gaps)
        self._gaps.clear()

    def _open_database(self) -> Database:
        if self._database is None:
            self._database = Database(self._file)
        if not self._recovered_previous_run:
            self._database.interrupt_unfinished_calls()
            self._recovered_previous_run = True
        return self._database

    def _attempt(self, action) -> bool:
        try:
            action()
        except Exception as error:
            if not self._failing:
                safe_detail = error if isinstance(error, (sqlite3.Error, OSError)) else ""
                log.error(
                    "El gateway no está registrando: %s %s", type(error).__name__, safe_detail
                )
            self._failing = True
            if self._database is not None:
                self._database.close()
                self._database = None
            return False
        if self._failing:
            log.warning("El gateway vuelve a registrar")
        self._failing = False
        return True


def _leave_without_breakdown(call: Call) -> None:
    call.interpreted = False
    if call.kind == "inference":
        call.breakdown = Breakdown(recognized=False)
        call.cost = Cost(missing="unknown_tokens")
