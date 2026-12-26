import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

from llm_gateway.storage.database import (
    HASH_DIGITS,
    DamagedContent,
    Database,
    NewerDatabase,
    OutdatedDatabase,
    Table,
)
from llm_gateway.views import (
    call_view,
    content_of,
    date_view,
    expiry_message,
    session_view,
    turn_view,
)

SHORTEST_PREFIX = 4
NAMES: dict[Table, str] = {"sessions": "sesión", "turns": "consulta", "calls": "llamada"}
BREAKDOWN_STATES = {
    "in_progress": "en curso",
    "pending": "pendiente",
    "unparsed": "sin desglosar",
    "complete": "completo",
    "not_applicable": "no aplica",
}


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
                return turn_view(database, found)
            return session_view(database, found)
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
            f"{row['id']}  {NAMES[table]:<8}  {date_view(row['started_at'])}"
            for table, row in matches
        )
        raise CannotShow(f"Hay {len(matches)} elementos que empiezan por {id_prefix}:\n{listed}")
    return matches[0]


def _nothing_found(id_prefix: str) -> CannotShow:
    return CannotShow(f"No existe ninguna llamada, consulta ni sesión que empiece por {id_prefix}")


def _show_call(database: Database, call: dict[str, Any], part: str | None) -> Any:
    content = content_of(database, call)
    if part is not None:
        if content is None:
            raise CannotShow(expiry_message(call["content_expired_at"]))
        return content.parts.get(part)
    shown = call_view(database, call, content)
    return shown | {"breakdown": BREAKDOWN_STATES[shown["breakdown"]]}
