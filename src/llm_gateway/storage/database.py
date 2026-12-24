import json
import sqlite3
from collections.abc import Iterable
from compression import zstd
from dataclasses import asdict
from pathlib import Path
from typing import Any

from llm_gateway.formats.breakdown import Breakdown
from llm_gateway.recording.call import Call, Gap
from llm_gateway.recording.content import StoredBody, rebuild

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
)


class NewerDatabase(Exception):
    pass


class OutdatedDatabase(Exception):
    pass


class DamagedContent(Exception):
    pass


class Database:
    def __init__(self, file: Path, *, read_only: bool = False) -> None:
        mode = "ro" if read_only else "rwc"
        self._connection = sqlite3.connect(
            f"{file.absolute().as_uri()}?mode={mode}", uri=True, isolation_level=None, timeout=5
        )
        try:
            if read_only:
                self._require_current_version()
            else:
                self._prepare()
        except BaseException:
            self._connection.close()
            raise

    def close(self) -> None:
        self._connection.close()

    def interrupt_unfinished_calls(self) -> None:
        self._connection.execute(
            "UPDATE calls SET outcome = 'incomplete' WHERE outcome = 'in_progress'"
        )

    def save_started(self, call: Call) -> None:
        with self._transaction():
            self._save_call(call)

    def save_finished(self, call: Call, bodies: dict[str, StoredBody]) -> None:
        with self._transaction():
            self._save_call(call)
            if call.breakdown is not None:
                self._write_breakdown(call.id, call.breakdown)
            for side, body in bodies.items():
                self._save_body(call.id, side, body)

    def calls_without_breakdown(self, limit: int) -> list[tuple[str, bool]]:
        rows = self._connection.execute(
            "SELECT id, interpreted FROM calls WHERE breakdown_pending = 1"
            " ORDER BY started_at DESC LIMIT ?",
            (limit,),
        )
        return [(call_id, bool(interpreted)) for call_id, interpreted in rows]

    def save_breakdown(self, call_id: str, breakdown: Breakdown) -> None:
        with self._transaction():
            self._write_breakdown(call_id, breakdown)
            self._connection.execute(
                "UPDATE calls SET interpreted = ?, breakdown_pending = 0 WHERE id = ?",
                (breakdown.recognized, call_id),
            )

    def save_gaps(self, gaps: Iterable[Gap]) -> None:
        with self._transaction():
            for gap in gaps:
                self._connection.execute(
                    "INSERT INTO recording_gaps (happened_at, agent, reason, call_id)"
                    " VALUES (?, ?, ?, ?)",
                    (gap.happened_at, gap.agent, gap.reason, gap.call_id),
                )
                self._connection.execute(
                    "UPDATE calls SET outcome = 'incomplete'"
                    " WHERE id = ? AND outcome = 'in_progress'",
                    (gap.call_id,),
                )

    def read_body(self, call_id: str, side: str) -> Any:
        body = self._connection.execute(
            "SELECT shape, layout FROM bodies WHERE call_id = ? AND side = ?", (call_id, side)
        ).fetchone()
        if body is None:
            return None
        shape, layout = body
        return rebuild(shape, json.loads(layout), self._read_blob)

    def find_calls(self, id_prefix: str) -> list[dict[str, Any]]:
        beyond_any_hexadecimal = id_prefix + "g"
        return self._rows(
            "SELECT * FROM calls WHERE id >= ? AND id < ? ORDER BY started_at",
            (id_prefix, beyond_any_hexadecimal),
        )

    def read_tool_uses(self, call_id: str) -> list[dict[str, Any]]:
        return self._rows(
            "SELECT position, name, tool_use_id AS id FROM tool_uses"
            " WHERE call_id = ? ORDER BY position",
            (call_id,),
        )

    def _rows(self, sql: str, parameters: tuple[Any, ...]) -> list[dict[str, Any]]:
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
                duration_ms, status, outcome, interpreted, request_headers, response_headers
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (id) DO UPDATE SET
                first_byte_ms = excluded.first_byte_ms,
                first_token_ms = excluded.first_token_ms,
                duration_ms = excluded.duration_ms,
                status = excluded.status,
                outcome = excluded.outcome,
                interpreted = excluded.interpreted,
                response_headers = excluded.response_headers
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
            ),
        )

    def _write_breakdown(self, call_id: str, breakdown: Breakdown) -> None:
        values = {
            "requested_model": breakdown.requested_model,
            "response_model": breakdown.response_model,
            "stop_reason": breakdown.stop_reason,
            "web_search_requests": breakdown.web_search_requests,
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
        self._migrate()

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
