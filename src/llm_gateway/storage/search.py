import hashlib
import json
import sqlite3
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from typing import Any

from llm_gateway.formats.searchable import readable_text
from llm_gateway.recording.content import Shape, decode_blob

SEARCHABLE_KEYS = {
    "request": ("system", "messages", "instructions", "input"),
    "response": ("content", "output", "choices", "error"),
}
TOKENIZER = "unicode61 remove_diacritics 2"
EXCERPT_WORDS = 24
EXCERPT_CHARACTERS = 300
BEFORE_ANY_MATCH = (2**63 - 1, "")

type ReadBlob = Callable[[str], bytes]
type Position = tuple[int, str]


@dataclass(frozen=True)
class Match:
    call_id: str
    agent: str
    started_at: int
    document_id: int

    @property
    def position(self) -> Position:
        return self.started_at, self.call_id


def index_call(connection: sqlite3.Connection, read_blob: ReadBlob, call_id: str) -> None:
    agent, started_at, conversation = connection.execute(
        "SELECT agent, started_at, coalesce(session_id, id) FROM calls WHERE id = ?", (call_id,)
    ).fetchone()
    bodies = connection.execute(
        "SELECT side, shape, layout FROM bodies WHERE call_id = ?", (call_id,)
    ).fetchall()
    for side, shape, layout in bodies:
        hashes, inline = _searchable(side, shape, json.loads(layout))
        documents = [
            _document_of_blob(connection, digest, read_blob) for digest in dict.fromkeys(hashes)
        ]
        if inline:
            documents.append(_document_of_call(connection, call_id, side, inline))
        connection.executemany(
            "INSERT INTO search_places (document_id, conversation, call_id, agent, started_at)"
            " VALUES (?, ?, ?, ?, ?) ON CONFLICT DO UPDATE SET call_id = excluded.call_id,"
            " started_at = excluded.started_at WHERE excluded.started_at < started_at",
            [(document, conversation, call_id, agent, started_at) for document in documents],
        )


def find_text(
    connection: sqlite3.Connection,
    text: str,
    *,
    agent: str | None,
    after: Position,
    excluded_calls: list[str],
    limit: int,
) -> list[Match]:
    rows = connection.execute(
        "SELECT call_id, agent, place.started_at, min(document_id) FROM search_index"
        " JOIN search_places AS place ON place.document_id = search_index.rowid"
        " WHERE search_index MATCH :words AND (:agent IS NULL OR agent = :agent)"
        " AND (place.started_at, call_id) < (:started_at, :call_id)"
        " AND call_id NOT IN (SELECT value FROM json_each(:excluded))"
        " GROUP BY call_id ORDER BY place.started_at DESC, call_id DESC LIMIT :limit",
        {
            "words": _literal_words(text),
            "agent": agent,
            "started_at": after[0],
            "call_id": after[1],
            "excluded": json.dumps(excluded_calls),
            "limit": limit,
        },
    )
    return [Match(*row) for row in rows]


def excerpts(
    connection: sqlite3.Connection, read_blob: ReadBlob, text: str, matches: list[Match]
) -> dict[int, str]:
    with closing(sqlite3.connect(":memory:")) as scratch:
        scratch.execute(
            f"CREATE VIRTUAL TABLE found USING fts5(text, tokenize = '{TOKENIZER}')"
        )
        for document in {match.document_id for match in matches}:
            scratch.execute(
                "INSERT INTO found (rowid, text) VALUES (?, ?)",
                (document, _read_document(connection, read_blob, document)),
            )
        rows = scratch.execute(
            "SELECT rowid, snippet(found, 0, '', '', '…', ?) FROM found WHERE found MATCH ?",
            (EXCERPT_WORDS, _literal_words(text)),
        )
        return {document: excerpt[:EXCERPT_CHARACTERS] for document, excerpt in rows}


def _literal_words(text: str) -> str:
    words = text.replace("\0", " ").split() or [""]
    return " ".join(f'"{word.replace('"', '""')}"' for word in words)


def _searchable(side: str, shape: Shape, layout: Any) -> tuple[list[str], list[Any]]:
    if shape != "object":
        return [layout], []
    hashes: list[str] = []
    inline = []
    for key, kind, stored in layout:
        if key not in SEARCHABLE_KEYS[side]:
            continue
        if kind == "list":
            hashes += stored
        elif kind == "blob":
            hashes.append(stored)
        else:
            inline.append(stored)
    return hashes, inline


def _document_of_blob(connection: sqlite3.Connection, digest: str, read_blob: ReadBlob) -> int:
    known = connection.execute(
        "SELECT document_id FROM search_sources WHERE blob_hash = ?", (digest,)
    ).fetchone()
    if known is not None:
        return known[0]
    document = _document_with(connection, readable_text(decode_blob(read_blob(digest))))
    connection.execute(
        "INSERT INTO search_sources (document_id, blob_hash) VALUES (?, ?)", (document, digest)
    )
    return document


def _document_of_call(
    connection: sqlite3.Connection, call_id: str, side: str, inline: list[Any]
) -> int:
    document = _document_with(connection, readable_text(inline))
    connection.execute(
        "INSERT INTO search_sources (document_id, call_id, side) VALUES (?, ?, ?)"
        " ON CONFLICT DO NOTHING",
        (document, call_id, side),
    )
    return document


def _document_with(connection: sqlite3.Connection, text: str) -> int:
    digest = hashlib.sha256(text.encode()).hexdigest()
    known = connection.execute(
        "SELECT id FROM search_documents WHERE text_hash = ?", (digest,)
    ).fetchone()
    if known is not None:
        return known[0]
    document = connection.execute(
        "INSERT INTO search_documents (text_hash) VALUES (?)", (digest,)
    ).lastrowid
    connection.execute("INSERT INTO search_index (rowid, text) VALUES (?, ?)", (document, text))
    return document


def _read_document(connection: sqlite3.Connection, read_blob: ReadBlob, document: int) -> str:
    digest, call_id, side = connection.execute(
        "SELECT blob_hash, call_id, side FROM search_sources WHERE document_id = ? LIMIT 1",
        (document,),
    ).fetchone()
    if digest is not None:
        return readable_text(decode_blob(read_blob(digest)))
    shape, layout = connection.execute(
        "SELECT shape, layout FROM bodies WHERE call_id = ? AND side = ?", (call_id, side)
    ).fetchone()
    _, inline = _searchable(side, shape, json.loads(layout))
    return readable_text(inline)
