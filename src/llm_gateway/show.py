import json
import sqlite3
from collections import defaultdict
from collections.abc import Iterable
from contextlib import closing
from dataclasses import fields
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from llm_gateway.formats.anthropic import content_parts
from llm_gateway.formats.breakdown import PART_NAMES, Tokens
from llm_gateway.pricing.cost import as_usd
from llm_gateway.sessions.totals import totals_of
from llm_gateway.storage.database import (
    DamagedContent,
    Database,
    NewerDatabase,
    OutdatedDatabase,
    Table,
)

SHORTEST_PREFIX = 4
NAMES: dict[Table, str] = {"sessions": "sesión", "turns": "consulta", "calls": "llamada"}
HASH_DIGITS = frozenset("0123456789abcdef")
TIMES = ("first_byte_ms", "first_token_ms", "duration_ms")


class CannotShow(Exception):
    pass


def show(database_file: Path, id_prefix: str, part: str | None) -> Any:
    if not database_file.exists() or not HASH_DIGITS.issuperset(id_prefix):
        raise _nothing_found(id_prefix)
    try:
        with closing(Database(database_file, access="read")) as database:
            table, found = _only_match(database, id_prefix)
            if table == "calls":
                return _show_call(database, found, part)
            if part is not None:
                raise CannotShow(
                    f"{id_prefix} es una {NAMES[table]}: solo las llamadas tienen partes"
                )
            if table == "turns":
                return _show_turn(database, found)
            return _show_session(database, found)
    except OutdatedDatabase:
        raise CannotShow(
            "La base es de una versión anterior: reinicia el gateway para actualizarla"
        ) from None
    except NewerDatabase:
        raise CannotShow("La base es de una versión más reciente de llm-gateway") from None
    except DamagedContent:
        raise CannotShow("El contenido guardado de la llamada está dañado") from None
    except sqlite3.Error as error:
        raise CannotShow(f"No se pudo leer {database_file}: {error}") from error


def _only_match(database: Database, id_prefix: str) -> tuple[Table, dict[str, Any]]:
    matches = [(table, row) for table in NAMES for row in database.find(table, id_prefix)]
    if not matches:
        raise _nothing_found(id_prefix)
    if len(matches) > 1:
        listed = "\n".join(
            f"{row['id']}  {NAMES[table]:<8}  {_date(row['started_at'])}" for table, row in matches
        )
        raise CannotShow(f"Hay {len(matches)} elementos que empiezan por {id_prefix}:\n{listed}")
    return matches[0]


def _nothing_found(id_prefix: str) -> CannotShow:
    return CannotShow(f"No existe ninguna llamada, consulta ni sesión que empiece por {id_prefix}")


def _show_session(database: Database, session: dict[str, Any]) -> dict[str, Any]:
    calls = database.calls_of("session", session["id"])
    calls_by_turn = defaultdict(list)
    for call in calls:
        calls_by_turn[call["turn_id"]].append(call)
    return {
        "type": "session",
        "id": session["id"],
        "agent": session["agent"],
        "origin": "inferred" if session["reported_id"] is None else "reported",
        "project": session["project"],
        "started_at": _date(session["started_at"]),
        "last_activity_at": _date(session["last_activity_at"]),
        **_totals(calls),
        "turns": [
            {
                "id": turn["id"],
                "order": order,
                "user_text": turn["user_text"],
                **_limits(turn),
                **_totals(calls_by_turn[turn["id"]]),
            }
            for order, turn in enumerate(database.turns_of(session["id"]), start=1)
        ],
    }


def _show_turn(database: Database, turn: dict[str, Any]) -> dict[str, Any]:
    calls = database.calls_of("turn", turn["id"])
    earlier = [other["id"] for other in database.turns_of(turn["session_id"])]
    return {
        "type": "turn",
        "id": turn["id"],
        "session_id": turn["session_id"],
        "order": earlier.index(turn["id"]) + 1,
        "user_text": turn["user_text"],
        **_limits(turn),
        **_totals(calls),
        "calls": [
            {
                "id": call["id"],
                "started_at": _date(call["started_at"]),
                "duration_ms": call["duration_ms"],
                "outcome": call["outcome"],
                "model": call["response_model"] or call["requested_model"],
                **_place(call),
                "usd": _usd(call["cost_picousd"]),
            }
            for call in calls
        ],
    }


def _limits(turn: dict[str, Any]) -> dict[str, Any]:
    return {
        "started_at": _date(turn["started_at"]),
        "ended_at": _date(turn["ended_at"]),
        "duration_ms": turn["ended_at"] - turn["started_at"],
    }


def _totals(calls: Iterable[dict[str, Any]]) -> dict[str, Any]:
    totals = totals_of(calls)
    return {
        "call_count": totals.calls,
        "cost": {
            "usd": _usd(totals.cost_picousd),
            "partial": totals.calls_without_cost > 0,
            "unpriced_calls": totals.calls_without_cost,
        },
        "tokens": {
            **totals.tokens,
            "partial": totals.calls_without_tokens > 0,
            "calls_without_tokens": totals.calls_without_tokens,
        },
    }


def _place(call: dict[str, Any]) -> dict[str, Any]:
    return {name: call[name] for name in ("thread", "subagent_id", "parent_subagent_id")}


def _usd(picousd: int | None) -> str | None:
    return None if picousd is None else as_usd(picousd)


def _show_call(database: Database, call: dict[str, Any], part: str | None) -> Any:
    parts = content_parts(
        database.read_body(call["id"], "request"), database.read_body(call["id"], "response")
    )
    if part is not None:
        return parts.get(part)
    tokens = {field.name: call[field.name] for field in fields(Tokens)}
    return {
        "type": "call",
        "id": call["id"],
        "session_id": call["session_id"],
        "turn_id": call["turn_id"],
        **_place(call),
        "agent": call["agent"],
        "kind": call["kind"],
        "method": call["method"],
        "path": call["path"],
        "started_at": _date(call["started_at"]),
        "status": call["status"],
        "outcome": call["outcome"],
        "breakdown": _breakdown_state(call),
        "requested_model": call["requested_model"],
        "response_model": call["response_model"],
        "stop_reason": call["stop_reason"],
        "times": {name: call[name] for name in TIMES},
        "tokens": tokens | {"input_total": Tokens(**tokens).input_total},
        "web_search_requests": call["web_search_requests"],
        "cost": {
            "usd": _usd(call["cost_picousd"]),
            "missing": call["cost_missing"],
            "applied_rate": json.loads(call["applied_rate"] or "null"),
        },
        "tool_uses": database.read_tool_uses(call["id"]),
        "part_bytes": {name: _size(parts.get(name)) for name in PART_NAMES},
    }


def _breakdown_state(call: dict[str, Any]) -> str:
    if call["outcome"] == "in_progress":
        return "en curso"
    if call["breakdown_pending"]:
        return "pendiente"
    if not call["interpreted"]:
        return "sin desglosar"
    return "completo" if call["kind"] == "inference" else "no aplica"


def _size(part: Any) -> int | None:
    if part is None:
        return None
    text = json.dumps(part, ensure_ascii=False, separators=(",", ":"))
    return len(text.encode("utf-8", "surrogatepass"))


def _date(milliseconds: int) -> str:
    return datetime.fromtimestamp(milliseconds / 1000, UTC).isoformat(timespec="milliseconds")
