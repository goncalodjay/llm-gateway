import json
import sqlite3
from compression import zstd
from pathlib import Path
from typing import Any

from llm_gateway.recording.content import StoredBody, split_json, split_text
from llm_gateway.storage.database import MIGRATIONS


def create_first_version(file: Path) -> sqlite3.Connection:
    file.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(file)
    connection.executescript(MIGRATIONS[0])
    connection.execute("PRAGMA user_version = 1")
    return connection


def add_call(
    connection: sqlite3.Connection,
    call_id: str,
    request: Any,
    response: Any,
    *,
    outcome: str = "ok",
    interpreted: int | None = 1,
    started_at: int = 1790000000000,
    request_headers: tuple[tuple[str, str], ...] = (),
) -> None:
    connection.execute(
        "INSERT INTO calls VALUES (?, 'claude', 'inference', 'POST', '/v1/messages',"
        " ?, 5, 9, 200, ?, ?, ?, '[]')",
        (call_id, started_at, outcome, interpreted, json.dumps(request_headers)),
    )
    for side, content in (("request", request), ("response", response)):
        if content is not None:
            body = split_text(content) if isinstance(content, str) else split_json(content)
            _add_body(connection, call_id, side, body)
    connection.commit()


def _add_body(connection: sqlite3.Connection, call_id: str, side: str, body: StoredBody) -> None:
    connection.execute(
        "INSERT INTO bodies VALUES (?, ?, ?, ?)",
        (call_id, side, body.shape, json.dumps(body.layout)),
    )
    for digest, content in body.blobs.items():
        connection.execute(
            "INSERT OR IGNORE INTO blobs VALUES (?, ?, ?)",
            (digest, len(content), zstd.compress(content)),
        )
        connection.execute("INSERT INTO body_blobs VALUES (?, ?, ?)", (call_id, side, digest))
