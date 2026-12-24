import json
import sqlite3
from contextlib import closing
from dataclasses import fields
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from llm_gateway.formats.anthropic import content_parts
from llm_gateway.formats.breakdown import PART_NAMES, Tokens
from llm_gateway.pricing.cost import as_usd
from llm_gateway.storage.database import DamagedContent, Database, NewerDatabase, OutdatedDatabase

SHORTEST_PREFIX = 4
HASH_DIGITS = frozenset("0123456789abcdef")
TIMES = ("first_byte_ms", "first_token_ms", "duration_ms")


class CannotShow(Exception):
    pass


def show_call(database_file: Path, id_prefix: str, part: str | None) -> Any:
    if not database_file.exists() or not HASH_DIGITS.issuperset(id_prefix):
        raise _no_such_call(id_prefix)
    try:
        with closing(Database(database_file, access="read")) as database:
            call = _only_match(database.find_calls(id_prefix), id_prefix)
            parts = content_parts(
                database.read_body(call["id"], "request"),
                database.read_body(call["id"], "response"),
            )
            if part is not None:
                return parts.get(part)
            return _summary(call, database.read_tool_uses(call["id"]), parts)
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


def _only_match(calls: list[dict[str, Any]], id_prefix: str) -> dict[str, Any]:
    if not calls:
        raise _no_such_call(id_prefix)
    if len(calls) > 1:
        matches = "\n".join(
            f"{call['id']}  {_date(call['started_at'])}  {call['agent']}  {call['path']}"
            for call in calls
        )
        raise CannotShow(f"Hay {len(calls)} llamadas que empiezan por {id_prefix}:\n{matches}")
    return calls[0]


def _no_such_call(id_prefix: str) -> CannotShow:
    return CannotShow(f"No existe ninguna llamada que empiece por {id_prefix}")


def _summary(
    call: dict[str, Any], tool_uses: list[dict[str, Any]], parts: dict[str, Any]
) -> dict[str, Any]:
    tokens = {field.name: call[field.name] for field in fields(Tokens)}
    return {
        "id": call["id"],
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
            "usd": None if call["cost_picousd"] is None else as_usd(call["cost_picousd"]),
            "missing": call["cost_missing"],
            "applied_rate": json.loads(call["applied_rate"] or "null"),
        },
        "tool_uses": tool_uses,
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
