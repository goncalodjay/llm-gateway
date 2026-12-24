import json
import sqlite3
from collections.abc import Iterable
from compression import zstd
from pathlib import Path
from typing import Any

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
)


class NewerDatabase(Exception):
    pass


class Database:
    def __init__(self, file: Path) -> None:
        self._connection = sqlite3.connect(file, isolation_level=None, timeout=5)
        try:
            self._connection.execute("PRAGMA auto_vacuum = INCREMENTAL")
            self._connection.execute("PRAGMA journal_mode = WAL")
            self._connection.execute("PRAGMA synchronous = NORMAL")
            self._connection.execute("PRAGMA foreign_keys = ON")
            self._migrate()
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
            for side, body in bodies.items():
                self._save_body(call.id, side, body)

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
        shape, layout = self._connection.execute(
            "SELECT shape, layout FROM bodies WHERE call_id = ? AND side = ?", (call_id, side)
        ).fetchone()
        return rebuild(shape, json.loads(layout), self._read_blob)

    def _read_blob(self, digest: str) -> bytes:
        (data,) = self._connection.execute(
            "SELECT data FROM blobs WHERE hash = ?", (digest,)
        ).fetchone()
        return zstd.decompress(data)

    def _save_call(self, call: Call) -> None:
        self._connection.execute(
            """
            INSERT INTO calls VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (id) DO UPDATE SET
                first_byte_ms = excluded.first_byte_ms,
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
                call.duration_ms,
                call.status,
                call.outcome,
                call.interpreted,
                json.dumps(call.request_headers),
                json.dumps(call.response_headers),
            ),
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

    def _migrate(self) -> None:
        (version,) = self._connection.execute("PRAGMA user_version").fetchone()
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
