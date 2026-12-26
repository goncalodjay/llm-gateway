import sqlite3
from typing import Literal

BOTH_SIDES = "('request', 'response')"
INDEX_PAGES_PER_STEP = 200
FREE_PAGES_PER_STEP = 256
FULL_REWRITE_OF_THE_INDEX = -INDEX_PAGES_PER_STEP
FEWEST_CHANGES_OF_A_MERGE = 2
FIRST_TOMBSTONE_PAGE = 1 << 53

type CleanupProblem = Literal["clock", "invalid_setting", "error"]


def has_content_since(connection: sqlite3.Connection, since: int, until: int) -> bool:
    found = connection.execute(
        "SELECT 1 FROM calls WHERE content_expired_at IS NULL AND started_at > ?"
        " AND started_at < ? LIMIT 1",
        (since, until),
    )
    return found.fetchone() is not None


def expire_calls(connection: sqlite3.Connection, before: int, now: int, limit: int) -> int:
    calls = connection.execute(
        "SELECT id, turn_id FROM calls WHERE content_expired_at IS NULL AND started_at < ?"
        " AND outcome != 'in_progress' AND breakdown_pending = 0 AND grouping_pending = 0"
        " ORDER BY started_at LIMIT ?",
        (before, limit),
    ).fetchall()
    for call_id, turn_id in calls:
        _delete_content(connection, call_id)
        _move_search_places(connection, call_id, before)
        connection.execute(
            "UPDATE calls SET request_headers = NULL, response_headers = NULL,"
            " search_pending = 0, content_expired_at = ? WHERE id = ?",
            (now, call_id),
        )
        connection.execute(
            "UPDATE turns SET user_text = NULL, content_expired_at = ? WHERE id = ?"
            " AND NOT EXISTS (SELECT 1 FROM calls WHERE turn_id = turns.id"
            " AND content_expired_at IS NULL)",
            (now, turn_id),
        )
    return len(calls)


def _delete_content(connection: sqlite3.Connection, call_id: str) -> None:
    blobs = connection.execute(
        "SELECT DISTINCT hash FROM body_blobs WHERE call_id = ?", (call_id,)
    ).fetchall()
    documents = connection.execute(
        "DELETE FROM search_sources WHERE call_id = ? RETURNING document_id", (call_id,)
    ).fetchall()
    connection.execute("DELETE FROM bodies WHERE call_id = ?", (call_id,))
    for (digest,) in blobs:
        is_used = connection.execute("SELECT 1 FROM body_blobs WHERE hash = ? LIMIT 1", (digest,))
        if is_used.fetchone() is None:
            documents += connection.execute(
                "DELETE FROM search_sources WHERE blob_hash = ? RETURNING document_id", (digest,)
            ).fetchall()
            connection.execute("DELETE FROM blobs WHERE hash = ?", (digest,))
    for (document,) in set(documents):
        without_text = connection.execute(
            "DELETE FROM search_documents WHERE id = :document AND NOT EXISTS"
            " (SELECT 1 FROM search_sources WHERE document_id = :document)",
            {"document": document},
        )
        if without_text.rowcount:
            connection.execute("DELETE FROM search_index WHERE rowid = ?", (document,))


def _move_search_places(connection: sqlite3.Connection, call_id: str, before: int) -> None:
    places = connection.execute(
        "SELECT document_id, conversation FROM search_places WHERE call_id = ?", (call_id,)
    ).fetchall()
    for document, conversation in places:
        place = {"document": document, "conversation": conversation, "before": before}
        next_call = connection.execute(
            "SELECT id, started_at FROM calls WHERE session_id = :conversation"
            " AND started_at >= :before AND EXISTS (SELECT 1 FROM search_sources AS source"
            " WHERE document_id = :document AND (source.call_id = calls.id OR EXISTS"
            " (SELECT 1 FROM body_blobs WHERE call_id = calls.id"
            f" AND side IN {BOTH_SIDES} AND hash = source.blob_hash)))"
            " ORDER BY started_at LIMIT 1",
            place,
        ).fetchone()
        if next_call is None:
            connection.execute(
                "DELETE FROM search_places WHERE document_id = :document"
                " AND conversation = :conversation",
                place,
            )
        else:
            connection.execute(
                "UPDATE search_places SET call_id = :id, started_at = :started_at"
                " WHERE document_id = :document AND conversation = :conversation",
                place | {"id": next_call[0], "started_at": next_call[1]},
            )


def index_keeps_deleted_words(connection: sqlite3.Connection) -> bool:
    found = connection.execute(
        "SELECT 1 FROM search_index_data WHERE id >= ? LIMIT 1", (FIRST_TOMBSTONE_PAGE,)
    )
    return found.fetchone() is not None


def erase_from_index(connection: sqlite3.Connection, *, starting: bool) -> bool:
    before = connection.total_changes
    connection.execute(
        "INSERT INTO search_index (search_index, rank) VALUES ('merge', ?)",
        (FULL_REWRITE_OF_THE_INDEX if starting else INDEX_PAGES_PER_STEP,),
    )
    return connection.total_changes - before >= FEWEST_CHANGES_OF_A_MERGE


def release_free_pages(connection: sqlite3.Connection) -> bool:
    (free_pages,) = connection.execute("PRAGMA freelist_count").fetchone()
    if free_pages == 0 or not gives_back_space(connection):
        return False
    connection.execute(f"PRAGMA incremental_vacuum({FREE_PAGES_PER_STEP})").fetchall()
    return True


def gives_back_space(connection: sqlite3.Connection) -> bool:
    incremental = 2
    return connection.execute("PRAGMA auto_vacuum").fetchone() == (incremental,)


def empty_write_ahead_log(connection: sqlite3.Connection) -> bool:
    (patience_ms,) = connection.execute("PRAGMA busy_timeout").fetchone()
    connection.execute("PRAGMA busy_timeout = 0")
    try:
        (is_busy, *_) = connection.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
    finally:
        connection.execute(f"PRAGMA busy_timeout = {patience_ms}")
    return not is_busy
