import json
import logging
import shutil
import sqlite3
from collections.abc import Iterable, Mapping
from compression import zstd
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from typing import Any, Literal

from llm_gateway.formats.breakdown import Breakdown, Tokens
from llm_gateway.pricing.cost import Cost
from llm_gateway.pricing.spend import AgentCost
from llm_gateway.recording.call import Call, Gap, Headers
from llm_gateway.recording.content import StoredBody, rebuild
from llm_gateway.sessions.context import CallContext
from llm_gateway.storage import expiry
from llm_gateway.storage.expiry import CleanupProblem
from llm_gateway.storage.search import TOKENIZER, index_call
from llm_gateway.storage.sessions import EndedCall, group_call

MIGRATIONS = (
    """
    CREATE TABLE calls (
        id TEXT PRIMARY KEY,
        agent TEXT NOT NULL,
        kind TEXT NOT NULL CHECK (kind IN ('inference', 'auxiliary')),
        method TEXT NOT NULL,
        path TEXT NOT NULL,
        started_at INTEGER NOT NULL,
        first_byte_ms INTEGER,
        duration_ms INTEGER,
        status INTEGER,
        outcome TEXT NOT NULL CHECK (outcome IN
            ('in_progress', 'ok', 'provider_error', 'incomplete', 'gateway_error')),
        interpreted INTEGER,
        request_headers TEXT,
        response_headers TEXT
    ) STRICT, WITHOUT ROWID;
    CREATE INDEX calls_by_agent ON calls (agent, started_at);
    CREATE TABLE blobs (
        hash TEXT PRIMARY KEY,
        size INTEGER NOT NULL,
        data BLOB NOT NULL
    ) STRICT;
    CREATE TABLE bodies (
        call_id TEXT NOT NULL REFERENCES calls (id) ON DELETE CASCADE,
        side TEXT NOT NULL CHECK (side IN ('request', 'response')),
        shape TEXT NOT NULL CHECK (shape IN ('object', 'value', 'text')),
        layout TEXT NOT NULL,
        PRIMARY KEY (call_id, side)
    ) STRICT, WITHOUT ROWID;
    CREATE TABLE body_blobs (
        call_id TEXT NOT NULL,
        side TEXT NOT NULL,
        hash TEXT NOT NULL REFERENCES blobs (hash),
        PRIMARY KEY (call_id, side, hash),
        FOREIGN KEY (call_id, side) REFERENCES bodies (call_id, side) ON DELETE CASCADE
    ) STRICT, WITHOUT ROWID;
    CREATE INDEX body_blobs_by_hash ON body_blobs (hash);
    CREATE TABLE recording_gaps (
        id INTEGER PRIMARY KEY,
        happened_at INTEGER NOT NULL,
        agent TEXT NOT NULL,
        reason TEXT NOT NULL,
        call_id TEXT
    ) STRICT;
    """,
    """
    ALTER TABLE calls ADD COLUMN first_token_ms INTEGER;
    ALTER TABLE calls ADD COLUMN requested_model TEXT;
    ALTER TABLE calls ADD COLUMN response_model TEXT;
    ALTER TABLE calls ADD COLUMN stop_reason TEXT;
    ALTER TABLE calls ADD COLUMN input_tokens INTEGER;
    ALTER TABLE calls ADD COLUMN cache_read_tokens INTEGER;
    ALTER TABLE calls ADD COLUMN cache_write_5m_tokens INTEGER;
    ALTER TABLE calls ADD COLUMN cache_write_1h_tokens INTEGER;
    ALTER TABLE calls ADD COLUMN output_tokens INTEGER;
    ALTER TABLE calls ADD COLUMN thinking_tokens INTEGER;
    ALTER TABLE calls ADD COLUMN web_search_requests INTEGER;
    ALTER TABLE calls ADD COLUMN breakdown_pending INTEGER NOT NULL DEFAULT 0;
    UPDATE calls SET breakdown_pending = 1 WHERE kind = 'inference' AND interpreted IS NOT NULL;
    CREATE INDEX calls_without_breakdown ON calls (started_at) WHERE breakdown_pending = 1;
    CREATE TABLE tool_uses (
        call_id TEXT NOT NULL REFERENCES calls (id) ON DELETE CASCADE,
        position INTEGER NOT NULL,
        name TEXT,
        tool_use_id TEXT,
        PRIMARY KEY (call_id, position)
    ) STRICT, WITHOUT ROWID;
    CREATE INDEX tool_uses_by_name ON tool_uses (name);
    """,
    """
    ALTER TABLE calls ADD COLUMN speed TEXT;
    ALTER TABLE calls ADD COLUMN inference_geo TEXT;
    ALTER TABLE calls ADD COLUMN cost_picousd INTEGER;
    ALTER TABLE calls ADD COLUMN cost_missing TEXT CHECK (cost_missing IN
        ('no_rate', 'unknown_tokens'));
    ALTER TABLE calls ADD COLUMN applied_rate TEXT;
    UPDATE calls SET breakdown_pending = 2
        WHERE kind = 'inference' AND interpreted IS NOT NULL AND breakdown_pending = 0;
    DROP INDEX calls_without_breakdown;
    CREATE INDEX calls_without_breakdown ON calls (started_at) WHERE breakdown_pending > 0;
    UPDATE calls SET cost_missing = 'unknown_tokens'
        WHERE kind = 'inference' AND interpreted IS NULL AND outcome != 'in_progress';
    CREATE INDEX calls_without_rate ON calls (id) WHERE cost_missing = 'no_rate';
    """,
    """
    CREATE TABLE sessions (
        id TEXT PRIMARY KEY,
        agent TEXT NOT NULL,
        reported_id TEXT,
        project TEXT,
        started_at INTEGER NOT NULL,
        last_activity_at INTEGER NOT NULL,
        history_hash TEXT,
        history_length INTEGER,
        history_at INTEGER,
        UNIQUE (agent, reported_id)
    ) STRICT, WITHOUT ROWID;
    CREATE INDEX sessions_by_history ON sessions (history_hash) WHERE reported_id IS NULL;
    CREATE INDEX sessions_by_activity ON sessions (last_activity_at);
    CREATE TABLE turns (
        id TEXT PRIMARY KEY,
        session_id TEXT NOT NULL REFERENCES sessions (id) ON DELETE CASCADE,
        started_at INTEGER NOT NULL,
        ended_at INTEGER NOT NULL,
        user_text TEXT,
        text_hash TEXT,
        position INTEGER,
        opened_by_main INTEGER NOT NULL DEFAULT 0
    ) STRICT, WITHOUT ROWID;
    CREATE INDEX turns_by_session ON turns (session_id, started_at);
    ALTER TABLE calls ADD COLUMN session_id TEXT REFERENCES sessions (id) ON DELETE SET NULL;
    ALTER TABLE calls ADD COLUMN turn_id TEXT REFERENCES turns (id) ON DELETE SET NULL;
    ALTER TABLE calls ADD COLUMN thread TEXT CHECK (thread IN ('main', 'subagent', 'secondary'));
    ALTER TABLE calls ADD COLUMN subagent_id TEXT;
    ALTER TABLE calls ADD COLUMN parent_subagent_id TEXT;
    ALTER TABLE calls ADD COLUMN grouping_pending INTEGER NOT NULL DEFAULT 0;
    CREATE INDEX calls_by_session ON calls (session_id, started_at);
    CREATE INDEX calls_by_turn ON calls (turn_id, started_at);
    CREATE INDEX calls_without_group ON calls (started_at) WHERE grouping_pending = 1;
    UPDATE calls SET grouping_pending = 1 WHERE outcome != 'in_progress';
    """,
    f"""
    CREATE INDEX calls_usage ON calls (
        started_at, agent, outcome, interpreted, breakdown_pending, cost_picousd,
        input_tokens, cache_read_tokens, cache_write_5m_tokens, cache_write_1h_tokens,
        output_tokens, response_model, requested_model, duration_ms, first_token_ms
    ) WHERE kind = 'inference';
    DROP INDEX calls_by_session;
    CREATE INDEX calls_by_session ON calls (
        session_id, started_at, kind, outcome, cost_picousd, input_tokens, cache_read_tokens,
        cache_write_5m_tokens, cache_write_1h_tokens, output_tokens
    );
    CREATE INDEX sessions_by_start ON sessions (started_at, id);
    ALTER TABLE calls ADD COLUMN search_pending INTEGER NOT NULL DEFAULT 0;
    UPDATE calls SET search_pending = 1 WHERE id IN (SELECT call_id FROM bodies);
    CREATE INDEX calls_without_search ON calls (started_at) WHERE search_pending = 1;
    CREATE VIRTUAL TABLE search_index USING fts5(
        text, content = '', contentless_delete = 1, tokenize = '{TOKENIZER}'
    );
    CREATE TABLE search_documents (
        id INTEGER PRIMARY KEY,
        text_hash TEXT NOT NULL UNIQUE
    ) STRICT;
    CREATE TABLE search_sources (
        document_id INTEGER NOT NULL REFERENCES search_documents (id) ON DELETE CASCADE,
        blob_hash TEXT UNIQUE REFERENCES blobs (hash) ON DELETE CASCADE,
        call_id TEXT REFERENCES calls (id) ON DELETE CASCADE,
        side TEXT,
        UNIQUE (call_id, side),
        CHECK ((blob_hash IS NULL) = (call_id IS NOT NULL AND side IS NOT NULL))
    ) STRICT;
    CREATE INDEX search_sources_by_document ON search_sources (document_id);
    CREATE TABLE search_places (
        document_id INTEGER NOT NULL REFERENCES search_documents (id) ON DELETE CASCADE,
        conversation TEXT NOT NULL,
        call_id TEXT NOT NULL REFERENCES calls (id) ON DELETE CASCADE,
        agent TEXT NOT NULL,
        started_at INTEGER NOT NULL,
        PRIMARY KEY (document_id, conversation)
    ) STRICT, WITHOUT ROWID;
    CREATE INDEX search_places_by_call ON search_places (call_id);
    """,
    """
    ALTER TABLE calls ADD COLUMN response_id TEXT;
    ALTER TABLE calls ADD COLUMN previous_response_id TEXT;
    CREATE INDEX calls_by_response ON calls (agent, response_id, started_at)
        WHERE response_id IS NOT NULL;
    """,
    """
    ALTER TABLE calls ADD COLUMN content_expired_at INTEGER;
    ALTER TABLE turns ADD COLUMN content_expired_at INTEGER;
    CREATE INDEX calls_with_content ON calls (started_at) WHERE content_expired_at IS NULL;
    CREATE TABLE cleanup (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        finished_at INTEGER,
        problem TEXT CHECK (problem IN ('clock', 'invalid_setting', 'error')),
        erasure_pending INTEGER NOT NULL DEFAULT 0
    ) STRICT;
    INSERT INTO cleanup (id) VALUES (1);
    """,
)


INTERRUPT = """
    UPDATE calls SET
        outcome = 'incomplete',
        grouping_pending = 1,
        cost_missing = CASE kind WHEN 'inference' THEN 'unknown_tokens' END
    WHERE outcome = 'in_progress'
"""

HASH_DIGITS = frozenset("0123456789abcdef")

DAY_MS = 24 * 60 * 60 * 1000
FIRST_VERSION_THAT_ERASES = 7
REWRITE_COPIES = 2

log = logging.getLogger(__name__)

type Table = Literal["calls", "turns", "sessions"]
type Access = Literal["own", "update", "read"]


class NewerDatabase(Exception):
    pass


class OutdatedDatabase(Exception):
    pass


class DamagedContent(Exception):
    pass


@dataclass(frozen=True)
class PreviousCall:
    id: str | None


@dataclass(frozen=True)
class CleanupState:
    finished_at: int | None
    problem: CleanupProblem | None


class Database:
    def __init__(self, file: Path, *, access: Access = "own") -> None:
        self._file = file
        mode = {"own": "rwc", "update": "rw", "read": "ro"}[access]
        self._connection = sqlite3.connect(
            f"{file.absolute().as_uri()}?mode={mode}", uri=True, isolation_level=None, timeout=5
        )
        try:
            if access == "own":
                self._prepare()
            else:
                self._require_current_version()
        except BaseException:
            self._connection.close()
            raise

    def close(self) -> None:
        self._connection.close()

    def interrupt_unfinished_calls(self) -> None:
        self._connection.execute(INTERRUPT)

    def save_started(self, call: Call) -> None:
        with self._transaction():
            self._save_call(call)

    def save_finished(self, call: Call, bodies: dict[str, StoredBody]) -> None:
        with self._transaction():
            self._save_call(call)
            for side, body in bodies.items():
                self._save_body(call.id, side, body)
            self._connection.execute(
                "UPDATE calls SET search_pending = 1 WHERE id = ?", (call.id,)
            )

    def calls_without_breakdown(self, limit: int) -> list[tuple[str, bool, bool | None]]:
        rows = self._connection.execute(
            "SELECT id, interpreted,"
            " CASE breakdown_pending WHEN 2 THEN output_tokens IS NOT NULL END"
            " FROM calls WHERE breakdown_pending > 0 ORDER BY started_at DESC LIMIT ?",
            (limit,),
        )
        return [
            (call_id, bool(interpreted), None if output_known is None else bool(output_known))
            for call_id, interpreted, output_known in rows
        ]

    def save_breakdown(self, call_id: str, breakdown: Breakdown, cost: Cost) -> None:
        with self._transaction():
            self._write_breakdown(call_id, breakdown)
            self._write_cost(call_id, cost)
            self._connection.execute(
                "UPDATE calls SET interpreted = ?, breakdown_pending = 0 WHERE id = ?",
                (breakdown.recognized, call_id),
            )

    def give_up_breakdown(self, call_id: str) -> None:
        self._connection.execute(
            "UPDATE calls SET interpreted = 0, breakdown_pending = 0,"
            " cost_missing = 'unknown_tokens' WHERE id = ?",
            (call_id,),
        )

    def calls_without_group(self, limit: int) -> list[tuple[str, str, str, Headers]]:
        rows = self._connection.execute(
            "SELECT id, agent, path, request_headers FROM calls WHERE grouping_pending = 1"
            " ORDER BY started_at LIMIT ?",
            (limit,),
        )
        return [
            (call_id, agent, path, json.loads(headers)) for call_id, agent, path, headers in rows
        ]

    def save_group(self, call_id: str, context: CallContext) -> None:
        with self._transaction():
            pending = self._connection.execute(
                "SELECT id, agent, kind = 'inference', started_at,"
                " started_at + coalesce(duration_ms, 0)"
                " FROM calls WHERE id = ? AND grouping_pending = 1",
                (call_id,),
            ).fetchone()
            if pending is not None:
                group_call(self._connection, EndedCall(*pending), context)

    def give_up_group(self, call_id: str) -> None:
        self._connection.execute("UPDATE calls SET grouping_pending = 0 WHERE id = ?", (call_id,))

    def calls_without_search(self, limit: int) -> list[str]:
        rows = self._connection.execute(
            "SELECT id FROM calls WHERE search_pending = 1 ORDER BY started_at DESC LIMIT ?",
            (limit,),
        )
        return [call_id for (call_id,) in rows]

    def index_call(self, call_id: str) -> None:
        with self._transaction():
            index_call(self._connection, self._read_blob, call_id)
            self.give_up_search(call_id)

    def give_up_search(self, call_id: str) -> None:
        self._connection.execute("UPDATE calls SET search_pending = 0 WHERE id = ?", (call_id,))

    def would_expire_recent_use(self, before: int, now: int) -> bool:
        (latest,) = self._connection.execute("SELECT max(started_at) FROM calls").fetchone()
        if latest is None or now - latest < DAY_MS:
            return False
        return expiry.has_content_since(self._connection, latest - DAY_MS, before)

    def expire_calls(self, before: int, now: int, limit: int) -> int:
        with self._transaction():
            expired = expiry.expire_calls(self._connection, before, now, limit)
            if expired:
                self._connection.execute("UPDATE cleanup SET erasure_pending = 1")
            return expired

    def has_erasure_pending(self) -> bool:
        return self._connection.execute("SELECT erasure_pending FROM cleanup").fetchone() == (1,)

    def index_keeps_deleted_words(self) -> bool:
        return expiry.index_keeps_deleted_words(self._connection)

    def erase_from_index(self, *, starting: bool) -> bool:
        return expiry.erase_from_index(self._connection, starting=starting)

    def release_free_pages(self) -> bool:
        return expiry.release_free_pages(self._connection)

    def empty_write_ahead_log(self) -> bool:
        return expiry.empty_write_ahead_log(self._connection)

    def note_erasure_done(self) -> None:
        self._connection.execute("UPDATE cleanup SET erasure_pending = 0")

    def save_cleanup(self, finished_at: int | None, problem: CleanupProblem | None) -> None:
        self._connection.execute(
            "UPDATE cleanup SET finished_at = coalesce(?, finished_at), problem = ?",
            (finished_at, problem),
        )

    def last_cleanup(self) -> CleanupState:
        return CleanupState(
            *self._connection.execute("SELECT finished_at, problem FROM cleanup").fetchone()
        )

    def calls_without_rate(self, after: str, limit: int) -> dict[str, Breakdown]:
        rows = self._rows(
            "SELECT * FROM calls WHERE cost_missing = 'no_rate' AND id > ? ORDER BY id LIMIT ?",
            (after, limit),
        )
        return {
            row["id"]: Breakdown(
                recognized=True,
                requested_model=row["requested_model"],
                response_model=row["response_model"],
                tokens=Tokens(**{field.name: row[field.name] for field in fields(Tokens)}),
                web_search_requests=row["web_search_requests"],
                speed=row["speed"],
                inference_geo=row["inference_geo"],
            )
            for row in rows
        }

    def save_missing_costs(self, costs: Mapping[str, Cost]) -> int:
        with self._transaction():
            return sum(self._write_cost(call_id, cost) for call_id, cost in costs.items())

    def cost_by_agent(self, start_ms: int, end_ms: int) -> dict[str, AgentCost]:
        rows = self._connection.execute(
            "SELECT agent, coalesce(sum(cost_picousd), 0), sum(cost_picousd IS NULL) FROM calls"
            " INDEXED BY calls_usage WHERE kind = 'inference' AND outcome != 'in_progress'"
            " AND started_at >= ? AND started_at < ? GROUP BY agent",
            (start_ms, end_ms),
        )
        return {agent: AgentCost(picousd, unpriced) for agent, picousd, unpriced in rows}

    def last_call_by_agent(self) -> dict[str, int]:
        return dict(
            self._connection.execute("SELECT agent, max(started_at) FROM calls GROUP BY agent")
        )

    def count_gaps(self, since_ms: int) -> int:
        (count,) = self._connection.execute(
            "SELECT count(*) FROM recording_gaps WHERE happened_at >= ?", (since_ms,)
        ).fetchone()
        return count

    def save_gaps(self, gaps: Iterable[Gap]) -> None:
        with self._transaction():
            for gap in gaps:
                self._connection.execute(
                    "INSERT INTO recording_gaps (happened_at, agent, reason, call_id)"
                    " VALUES (?, ?, ?, ?)",
                    (gap.happened_at, gap.agent, gap.reason, gap.call_id),
                )
                self._connection.execute(f"{INTERRUPT} AND id = ?", (gap.call_id,))

    def read_body(self, call_id: str, side: str) -> Any:
        body = self._connection.execute(
            "SELECT shape, layout FROM bodies WHERE call_id = ? AND side = ?", (call_id, side)
        ).fetchone()
        if body is None:
            return None
        shape, layout = body
        return rebuild(shape, json.loads(layout), self._read_blob)

    def previous_call(self, call_id: str) -> PreviousCall | None:
        found = self._connection.execute(
            "SELECT previous_response_id, (SELECT earlier.id FROM calls AS earlier"
            " WHERE earlier.agent = calls.agent"
            " AND earlier.response_id = calls.previous_response_id"
            " AND earlier.started_at <= calls.started_at AND earlier.id != calls.id"
            " ORDER BY earlier.started_at DESC LIMIT 1) FROM calls WHERE id = ?",
            (call_id,),
        ).fetchone()
        return None if found is None or found[0] is None else PreviousCall(found[1])

    def find(self, table: Table, id_prefix: str) -> list[dict[str, Any]]:
        beyond_any_hexadecimal = id_prefix + "g"
        return self._rows(
            f"SELECT * FROM {table} WHERE id >= ? AND id < ? ORDER BY started_at",
            (id_prefix, beyond_any_hexadecimal),
        )

    def calls_of(self, owner: Literal["session", "turn"], owner_id: str) -> list[dict[str, Any]]:
        return self._rows(
            f"SELECT * FROM calls WHERE {owner}_id = ? ORDER BY started_at, id", (owner_id,)
        )

    def calls_in_progress(self, agent: str) -> list[dict[str, Any]]:
        return self._rows(
            "SELECT id, started_at, request_headers FROM calls INDEXED BY calls_usage"
            " WHERE kind = 'inference' AND outcome = 'in_progress' AND agent = ?"
            " ORDER BY started_at, id",
            (agent,),
        )

    def turns_of(self, session_id: str) -> list[dict[str, Any]]:
        return self._rows(
            "SELECT * FROM turns WHERE session_id = ? ORDER BY started_at, position, text_hash",
            (session_id,),
        )

    def tools_by_turn(self, session_id: str) -> dict[str, dict[str | None, int]]:
        tools: dict[str, dict[str | None, int]] = {}
        for turn_id, name, count in self._connection.execute(
            "SELECT turn_id, name, count(*) FROM calls JOIN tool_uses ON call_id = calls.id"
            " WHERE session_id = ? AND turn_id IS NOT NULL"
            " GROUP BY turn_id, name ORDER BY count(*) DESC, name",
            (session_id,),
        ):
            tools.setdefault(turn_id, {})[name] = count
        return tools

    def read_tool_uses(self, call_id: str) -> list[dict[str, Any]]:
        return self._rows(
            "SELECT position, name, tool_use_id AS id FROM tool_uses"
            " WHERE call_id = ? ORDER BY position",
            (call_id,),
        )

    def _rows(
        self, sql: str, parameters: tuple[Any, ...] | dict[str, Any]
    ) -> list[dict[str, Any]]:
        cursor = self._connection.execute(sql, parameters)
        names = [column[0] for column in cursor.description]
        return [dict(zip(names, row)) for row in cursor]

    def _read_blob(self, digest: str) -> bytes:
        blob = self._connection.execute(
            "SELECT data FROM blobs WHERE hash = ?", (digest,)
        ).fetchone()
        if blob is None:
            raise DamagedContent
        try:
            return zstd.decompress(blob[0])
        except zstd.ZstdError as error:
            raise DamagedContent from error

    def _save_call(self, call: Call) -> None:
        self._connection.execute(
            """
            INSERT INTO calls (
                id, agent, kind, method, path, started_at, first_byte_ms, first_token_ms,
                duration_ms, status, outcome, interpreted, request_headers, response_headers,
                grouping_pending, response_id, previous_response_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (id) DO UPDATE SET
                first_byte_ms = excluded.first_byte_ms,
                first_token_ms = excluded.first_token_ms,
                duration_ms = excluded.duration_ms,
                status = excluded.status,
                outcome = excluded.outcome,
                interpreted = excluded.interpreted,
                response_headers = excluded.response_headers,
                grouping_pending = excluded.grouping_pending,
                response_id = excluded.response_id,
                previous_response_id = excluded.previous_response_id
            """,
            (
                call.id,
                call.agent,
                call.kind,
                call.method,
                call.path,
                call.started_at,
                call.first_byte_ms,
                call.first_token_ms,
                call.duration_ms,
                call.status,
                call.outcome,
                call.interpreted,
                json.dumps(call.request_headers),
                json.dumps(call.response_headers),
                call.outcome != "in_progress",
                call.link.response_id,
                call.link.previous_response_id,
            ),
        )
        if call.breakdown is not None:
            self._write_breakdown(call.id, call.breakdown)
        if call.cost is not None:
            self._write_cost(call.id, call.cost)

    def _write_breakdown(self, call_id: str, breakdown: Breakdown) -> None:
        values = {
            "requested_model": breakdown.requested_model,
            "response_model": breakdown.response_model,
            "stop_reason": breakdown.stop_reason,
            "web_search_requests": breakdown.web_search_requests,
            "speed": breakdown.speed,
            "inference_geo": breakdown.inference_geo,
            **asdict(breakdown.tokens),
        }
        assignments = ", ".join(f"{column} = :{column}" for column in values)
        self._connection.execute(
            f"UPDATE calls SET {assignments} WHERE id = :id", values | {"id": call_id}
        )
        self._connection.execute("DELETE FROM tool_uses WHERE call_id = ?", (call_id,))
        self._connection.executemany(
            "INSERT INTO tool_uses VALUES (?, ?, ?, ?)",
            [
                (call_id, position, tool.name, tool.id)
                for position, tool in enumerate(breakdown.tool_uses)
            ],
        )

    def _write_cost(self, call_id: str, cost: Cost) -> int:
        rate = None if cost.rate is None else json.dumps(cost.rate_data)
        return self._connection.execute(
            "UPDATE calls SET cost_picousd = ?, cost_missing = ?, applied_rate = ?"
            " WHERE id = ? AND cost_picousd IS NULL",
            (cost.picousd, cost.missing, rate, call_id),
        ).rowcount

    def _save_body(self, call_id: str, side: str, body: StoredBody) -> None:
        self._connection.execute(
            "INSERT INTO bodies VALUES (?, ?, ?, ?)",
            (call_id, side, body.shape, json.dumps(body.layout)),
        )
        for digest, content in body.blobs.items():
            known = self._connection.execute("SELECT 1 FROM blobs WHERE hash = ?", (digest,))
            if known.fetchone() is None:
                self._connection.execute(
                    "INSERT INTO blobs VALUES (?, ?, ?)",
                    (digest, len(content), zstd.compress(content)),
                )
            self._connection.execute(
                "INSERT INTO body_blobs VALUES (?, ?, ?)", (call_id, side, digest)
            )

    def _version(self) -> int:
        (version,) = self._connection.execute("PRAGMA user_version").fetchone()
        return version

    def _require_current_version(self) -> None:
        version = self._version()
        if version > len(MIGRATIONS):
            raise NewerDatabase
        if version < len(MIGRATIONS):
            raise OutdatedDatabase

    def _prepare(self) -> None:
        self._connection.execute("PRAGMA auto_vacuum = INCREMENTAL")
        self._connection.execute("PRAGMA journal_mode = WAL")
        self._connection.execute("PRAGMA synchronous = NORMAL")
        self._connection.execute("PRAGMA foreign_keys = ON")
        self._connection.execute("PRAGMA secure_delete = ON")
        previous_version = self._version()
        self._migrate()
        kept_deleted_content = 0 < previous_version < FIRST_VERSION_THAT_ERASES
        if kept_deleted_content or not expiry.gives_back_space(self._connection):
            self._rewrite()

    def _rewrite(self) -> None:
        size = self._file.stat().st_size
        if shutil.disk_usage(self._file.parent).free < size * REWRITE_COPIES:
            log.warning("No hay espacio para compactar la base: se necesita el doble de su tamaño")
            return
        try:
            self._connection.execute("VACUUM")
            self.empty_write_ahead_log()
        except sqlite3.Error as error:
            log.warning("No se pudo compactar la base: %s", error)

    def _migrate(self) -> None:
        version = self._version()
        if version > len(MIGRATIONS):
            raise NewerDatabase
        for number, script in enumerate(MIGRATIONS[version:], start=version + 1):
            self._connection.executescript(
                f"BEGIN IMMEDIATE; {script} PRAGMA user_version = {number}; COMMIT;"
            )

    def _transaction(self) -> _Transaction:
        return _Transaction(self._connection)


class _Transaction:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    def __enter__(self) -> None:
        self._connection.execute("BEGIN IMMEDIATE")

    def __exit__(self, error_type: object, *_: object) -> None:
        if error_type is None:
            self._connection.execute("COMMIT")
        elif self._connection.in_transaction:
            self._connection.execute("ROLLBACK")
