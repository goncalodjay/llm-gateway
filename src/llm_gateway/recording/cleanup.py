import logging
import time
from collections.abc import Callable
from pathlib import Path

from llm_gateway.config import ConfigError, load_content_days
from llm_gateway.storage.database import DAY_MS, Database
from llm_gateway.storage.expiry import CleanupProblem

FIRST_CLEANUP_SECONDS = 60
SECONDS_BETWEEN_CLEANUPS = 6 * 60 * 60
CALLS_PER_STEP = 10
SECONDS_BETWEEN_LOG_ATTEMPTS = 1
MOST_LOG_ATTEMPTS = 30

log = logging.getLogger(__name__)

type Step = Callable[[Database], None]


class ContentStillReadable(Exception):
    pass


class ContentCleanup:
    def __init__(self, config_file: Path, first_after: float = FIRST_CLEANUP_SECONDS) -> None:
        self._config_file = config_file
        self._next_at = time.monotonic() + first_after
        self._step: Step = self._begin
        self._problem: CleanupProblem | None = None
        self._before = 0
        self._finished = False
        self._expired_calls = 0
        self._starts_index = True
        self._log_attempts = 0

    def seconds_until_due(self) -> float:
        return max(0, self._next_at - time.monotonic())

    def advance(self, database: Database) -> None:
        self._step(database)

    def postpone(self) -> None:
        self._step = self._begin
        self._next_at = time.monotonic() + SECONDS_BETWEEN_CLEANUPS

    def _begin(self, database: Database) -> None:
        self._problem = None
        self._expired_calls = 0
        try:
            days = load_content_days(self._config_file)
        except (ConfigError, OSError) as error:
            log.warning("No se borra contenido: %s", error)
            self._problem, days = "invalid_setting", 0
        now = _now()
        self._before = now - days * DAY_MS
        if days == 0 or self._before <= 0:
            self._erase_leftovers(database)
        elif database.would_expire_recent_use(self._before, now):
            log.warning(
                "No se borra contenido: hay llamadas del último día de uso que ya habrían"
                " caducado. Comprueba la fecha del sistema"
            )
            self._problem = "clock"
            self._erase_leftovers(database)
        else:
            self._step = self._expire

    def _expire(self, database: Database) -> None:
        expired = database.expire_calls(self._before, _now(), CALLS_PER_STEP)
        self._expired_calls += expired
        if expired == 0:
            self._erase_leftovers(database, finished=True)

    def _erase_leftovers(self, database: Database, *, finished: bool = False) -> None:
        self._finished = finished
        if database.has_erasure_pending():
            self._starts_index = True
            self._log_attempts = 0
            self._step = self._erase_from_index
        else:
            self._finish(database)

    def _erase_from_index(self, database: Database) -> None:
        if database.index_keeps_deleted_words():
            advanced = database.erase_from_index(starting=self._starts_index)
            self._starts_index = not advanced
        else:
            self._step = self._release_space

    def _release_space(self, database: Database) -> None:
        if not database.release_free_pages():
            self._step = self._empty_log

    def _empty_log(self, database: Database) -> None:
        if database.empty_write_ahead_log():
            database.note_erasure_done()
            self._finish(database)
            return
        self._log_attempts += 1
        if self._log_attempts == MOST_LOG_ATTEMPTS:
            raise ContentStillReadable
        self._next_at = time.monotonic() + SECONDS_BETWEEN_LOG_ATTEMPTS

    def _finish(self, database: Database) -> None:
        database.save_cleanup(_now() if self._finished else None, self._problem)
        if self._expired_calls:
            log.info("Contenido caducado y borrado de %d llamadas", self._expired_calls)
        self.postpone()


def _now() -> int:
    return int(time.time() * 1000)
