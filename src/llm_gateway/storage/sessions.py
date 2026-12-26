import json
import secrets
import sqlite3
from dataclasses import dataclass

from llm_gateway.sessions.context import CallContext
from llm_gateway.sessions.grouping import CurrentTurn, Thread, placement_of, thread_of

INFERRED_SESSION_IDLE_MS = 24 * 60 * 60 * 1000
STORED_TEXT_CHARACTERS = 10_000
LATEST_TURN_FIRST = "started_at DESC, position DESC, text_hash DESC"


@dataclass(frozen=True)
class EndedCall:
    id: str
    agent: str
    is_inference: bool
    started_at: int
    ended_at: int


def group_call(connection: sqlite3.Connection, call: EndedCall, context: CallContext) -> None:
    session_id = _find_session(connection, call, context) or _new_session(connection, call, context)
    thread = turn_id = None
    if session_id is not None and call.is_inference:
        thread, turn_id = _place(connection, call, context, session_id)
    connection.execute(
        "UPDATE calls SET session_id = ?, turn_id = ?, thread = ?, subagent_id = ?,"
        " parent_subagent_id = ?, grouping_pending = 0 WHERE id = ?",
        (session_id, turn_id, thread, context.subagent, context.parent_subagent, call.id),
    )
    if session_id is not None:
        _update_session(connection, call, context, session_id, thread)
    if turn_id is not None:
        _refresh_limits(connection, turn_id)


def _find_session(
    connection: sqlite3.Connection, call: EndedCall, context: CallContext
) -> str | None:
    if context.session is not None:
        found = connection.execute(
            "SELECT id FROM sessions WHERE agent = ? AND reported_id = ?",
            (call.agent, context.session),
        ).fetchone()
    else:
        found = connection.execute(
            "SELECT id FROM sessions WHERE agent = ? AND reported_id IS NULL"
            " AND history_hash IN (SELECT value FROM json_each(?)) AND last_activity_at >= ?"
            " ORDER BY history_length DESC, last_activity_at DESC LIMIT 1",
            (
                call.agent,
                json.dumps(context.history if call.is_inference else ()),
                call.started_at - INFERRED_SESSION_IDLE_MS,
            ),
        ).fetchone()
    return found and found[0]


def _new_session(
    connection: sqlite3.Connection, call: EndedCall, context: CallContext
) -> str | None:
    if context.session is None and not (call.is_inference and context.history):
        return None
    session_id = secrets.token_hex(20)
    connection.execute(
        "INSERT INTO sessions (id, agent, reported_id, started_at, last_activity_at)"
        " VALUES (?, ?, ?, ?, ?)",
        (session_id, call.agent, context.session, call.started_at, call.ended_at),
    )
    return session_id


def _place(
    connection: sqlite3.Connection, call: EndedCall, context: CallContext, session_id: str
) -> tuple[Thread, str]:
    (main_history,) = connection.execute(
        "SELECT history_hash FROM sessions WHERE id = ?", (session_id,)
    ).fetchone()
    thread = thread_of(context, main_history)
    if thread == "subagent" and (turn_id := _turn_of_subagent(connection, context, session_id)):
        return thread, turn_id

    nearby = [
        turn_id
        for (turn_id,) in connection.execute(
            "SELECT * FROM (SELECT id FROM turns WHERE session_id = :session AND started_at <= :at"
            f" ORDER BY {LATEST_TURN_FIRST} LIMIT 1) UNION ALL"
            " SELECT * FROM (SELECT id FROM turns WHERE session_id = :session AND started_at > :at"
            " ORDER BY started_at, position, text_hash LIMIT 1)",
            {"session": session_id, "at": call.started_at},
        )
    ]
    for turn_id in nearby:
        turn = _read_turn(connection, turn_id, call.started_at)
        match placement_of(context, thread, turn, main_history):
            case "join":
                return thread, turn_id
            case "adopt":
                _set_message(connection, turn_id, context, thread)
                return thread, turn_id
    return thread, _open_turn(connection, call, context, session_id, thread)


def _turn_of_subagent(
    connection: sqlite3.Connection, context: CallContext, session_id: str
) -> str | None:
    found = connection.execute(
        "SELECT turn_id FROM calls WHERE session_id = ? AND subagent_id = ?"
        " AND turn_id IS NOT NULL ORDER BY started_at LIMIT 1",
        (session_id, context.subagent),
    ).fetchone()
    return found and found[0]


def _read_turn(connection: sqlite3.Connection, turn_id: str, before: int) -> CurrentTurn:
    digest, position, opened_by_main = connection.execute(
        "SELECT text_hash, position, opened_by_main FROM turns WHERE id = ?", (turn_id,)
    ).fetchone()
    last_main_call = connection.execute(
        "SELECT stop_reason IN ('tool_use', 'tool_calls') OR stop_reason = 'completed'"
        " AND EXISTS (SELECT 1 FROM tool_uses WHERE call_id = calls.id)"
        " FROM calls WHERE turn_id = ? AND thread = 'main' AND started_at < ?"
        " ORDER BY started_at DESC LIMIT 1",
        (turn_id, before),
    ).fetchone()
    return CurrentTurn(digest, position, bool(opened_by_main), last_main_call == (1,))


def _open_turn(
    connection: sqlite3.Connection,
    call: EndedCall,
    context: CallContext,
    session_id: str,
    thread: Thread,
) -> str:
    turn_id = secrets.token_hex(20)
    connection.execute(
        "INSERT INTO turns (id, session_id, started_at, ended_at) VALUES (?, ?, ?, ?)",
        (turn_id, session_id, call.started_at, call.ended_at),
    )
    _set_message(connection, turn_id, context, thread)
    _claim_calls_it_caused(connection, session_id, turn_id, call.started_at)
    return turn_id


def _set_message(
    connection: sqlite3.Connection, turn_id: str, context: CallContext, thread: Thread
) -> None:
    message = context.user_message
    if message is None:
        return
    connection.execute(
        "UPDATE turns SET user_text = ?, text_hash = ?, position = ?, opened_by_main = ?,"
        " content_expired_at = NULL WHERE id = ?",
        (
            message.text[:STORED_TEXT_CHARACTERS],
            message.text_hash,
            message.position,
            thread == "main",
            turn_id,
        ),
    )


def _claim_calls_it_caused(
    connection: sqlite3.Connection, session_id: str, turn_id: str, started_at: int
) -> None:
    earlier = connection.execute(
        "SELECT id FROM turns WHERE session_id = ? AND started_at < ?"
        f" ORDER BY {LATEST_TURN_FIRST} LIMIT 1",
        (session_id, started_at),
    ).fetchone()
    if earlier is None:
        return
    connection.execute(
        "UPDATE calls SET turn_id = :turn WHERE turn_id = :earlier AND started_at >= :at"
        " AND (thread = 'secondary' OR thread = 'subagent' AND subagent_id NOT IN"
        " (SELECT subagent_id FROM calls WHERE turn_id = :earlier AND thread = 'subagent'"
        " AND started_at < :at))",
        {"turn": turn_id, "earlier": earlier[0], "at": started_at},
    )
    _refresh_limits(connection, *earlier)


def _refresh_limits(connection: sqlite3.Connection, turn_id: str) -> None:
    connection.execute(
        "UPDATE turns SET (started_at, ended_at) ="
        " (SELECT min(started_at), max(started_at + coalesce(duration_ms, 0))"
        " FROM calls WHERE turn_id = turns.id) WHERE id = ?",
        (turn_id,),
    )


def _update_session(
    connection: sqlite3.Connection,
    call: EndedCall,
    context: CallContext,
    session_id: str,
    thread: Thread | None,
) -> None:
    connection.execute(
        "UPDATE sessions SET started_at = min(started_at, ?),"
        " last_activity_at = max(last_activity_at, ?) WHERE id = ?",
        (call.started_at, call.ended_at, session_id),
    )
    if thread in ("main", "secondary") and context.project is not None:
        connection.execute(
            "UPDATE sessions SET project = ? WHERE id = ? AND project IS NULL",
            (context.project, session_id),
        )
    if not context.history or thread not in ("main", "secondary") or context.is_housekeeping:
        return
    connection.execute(
        "UPDATE sessions SET history_hash = ?, history_length = ?, history_at = ?"
        " WHERE id = ? AND (history_hash IS NULL OR (? AND coalesce(history_at, 0) <= ?))",
        (
            context.history[-1],
            len(context.history),
            call.started_at if thread == "main" else None,
            session_id,
            thread == "main",
            call.started_at,
        ),
    )
