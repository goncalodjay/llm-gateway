import os
import sqlite3
import sys
import time
from contextlib import closing
from datetime import datetime
from pathlib import Path

from llm_gateway.agents.adapters import ADAPTERS
from llm_gateway.agents.connection import AgentConnections, CannotChange, Ending, State
from llm_gateway.agents.registry import Connection
from llm_gateway.config import (
    DEFAULT_PORT,
    DEFAULT_UPSTREAMS,
    Config,
    ConfigError,
    Paths,
    load_config,
    load_content_days,
)
from llm_gateway.service import systemd
from llm_gateway.service.health import gateway_responds
from llm_gateway.storage.database import (
    DAY_MS,
    CleanupState,
    Database,
    NewerDatabase,
    OutdatedDatabase,
)
from llm_gateway.storage.expiry import CleanupProblem

DONE, FAILED, NEEDS_CONFIRMATION, NOT_RESPONDING = 0, 1, 2, 3

STATES: dict[State, str] = {
    "connected": "conectado",
    "old_address": "conectado a un puerto anterior: repite connect",
    "other_provider": "conectado, pero usa otro proveedor: sus llamadas no pasan por el gateway",
    "disconnected": "desconectado",
    "modified": "modificado a mano",
    "unreadable": "no se puede leer",
    "not_installed": "no instalado",
}
CLEANUP_PROBLEMS: dict[CleanupProblem, str] = {
    "clock": "Detenida: borraría llamadas del último día de uso; comprueba la fecha del sistema",
    "invalid_setting": "Detenida: retention.content_days no era válido",
    "error": "La última falló; se repetirá. Mira el log",
}
ENDINGS: dict[Ending, str] = {
    "restored": "desconectado",
    "already_restored": "ya estaba desconectado",
    "changed_by_user": "la dirección se cambió a mano después de conectar, así que no se toca",
    "file_missing": "su archivo de configuración ya no existe",
}


def connect(agent: str, config_dir: Path | None, confirmed: bool) -> int:
    paths = Paths.from_environment()
    config = load_config(paths.config_file)
    adapter = ADAPTERS[agent]
    profile = _profile(agent, config_dir)
    if not gateway_responds(config.port):
        raise CannotChange("El gateway no está en marcha. Ejecuta: llm-gateway service install")
    connections = AgentConnections(paths, config)
    change = connections.plan(agent, profile)
    if change is None:
        print(f"{adapter.title} ya está conectado en {profile}")
        return DONE

    print(f"Archivo: {change.connection.file}")
    print(f"Clave:   {adapter.setting}")
    print(f"Actual:  {change.current or '(sin definir)'}")
    print(f"Nuevo:   {adapter.literal(change.address)}")
    if change.destination is not None:
        print(f"El gateway enviará las llamadas a {change.destination}")
    if adapter.warning is not None:
        print(adapter.warning)
    if (refusal := _refusal(confirmed)) is not None:
        return refusal
    connections.connect(change)
    print(f"{adapter.title} conectado. Reinicia las sesiones que tengas abiertas.")
    return DONE


def disconnect(agent: str | None, config_dir: Path | None, confirmed: bool) -> int:
    paths = Paths.from_environment()
    connections = AgentConnections(paths, _config_or_default(paths))
    if agent is None:
        if config_dir is not None:
            raise CannotChange("--all no admite --config-dir")
        chosen = connections.connected()
    else:
        found = connections.find(agent, _profile(agent, config_dir))
        chosen = () if found is None else (found,)
    if not chosen:
        print("No hay nada que desconectar")
        return DONE

    for connection in chosen:
        print(f"{connection.file}: {_description(connection)}")
    if (refusal := _refusal(confirmed)) is not None:
        return refusal
    result = DONE
    for connection in chosen:
        try:
            print(f"{connection.profile}: {ENDINGS[connections.disconnect(connection)]}")
        except (CannotChange, OSError) as error:
            print(error, file=sys.stderr)
            result = FAILED
    print("Reinicia las sesiones que tengas abiertas.")
    return result


def status() -> int:
    paths = Paths.from_environment()
    config = load_config(paths.config_file)
    responds = gateway_responds(config.port)
    print(f"Servicio: {'activo' if systemd.is_active() else 'inactivo'}")
    answer = "responde" if responds else "no responde"
    print(f"Gateway:  {answer} en http://127.0.0.1:{config.port}")
    last_calls, gaps, cleanup = _recorded(paths)
    print(f"Llamadas sin registrar en las últimas 24 h: {'desconocido' if gaps is None else gaps}")
    print(f"Base de datos: {_size_of_database(paths.database)}")
    print(f"Contenido: {_retention(paths.config_file)}. Última limpieza: {_cleanup_text(cleanup)}")
    for row in AgentConnections(paths, config).states():
        if last_calls is None:
            last = "desconocida"
        elif row.agent in last_calls:
            last = _local_time(last_calls[row.agent])
        else:
            last = "ninguna"
        print(f"{row.agent}  {row.profile}  {STATES[row.state]}  última llamada: {last}")
    return DONE if responds else NOT_RESPONDING


def manage_service(action: str) -> int:
    paths = Paths.from_environment()
    if action == "install":
        port = load_config(paths.config_file).port
        systemd.install(port)
        print(f"Servicio en marcha en http://127.0.0.1:{port}")
        return DONE
    if AgentConnections(paths, _config_or_default(paths)).connected():
        raise CannotChange(
            "Hay agentes conectados que dejarían de funcionar."
            " Ejecuta antes: llm-gateway disconnect --all"
        )
    removed = systemd.uninstall()
    print("Servicio eliminado. Los datos se conservan" if removed else "No estaba instalado")
    return DONE


def _profile(agent: str, config_dir: Path | None) -> Path:
    chosen = ADAPTERS[agent].default_profile() if config_dir is None else config_dir
    return Path(os.path.abspath(chosen.expanduser()))


def _config_or_default(paths: Paths) -> Config:
    try:
        return load_config(paths.config_file)
    except (ConfigError, OSError):
        return Config(DEFAULT_PORT, DEFAULT_UPSTREAMS)


def _description(connection: Connection) -> str:
    setting = ADAPTERS[connection.agent].setting
    if connection.previous is None:
        return f"se quitará {setting}"
    return f"{setting} volverá a ser {connection.previous}"


def _refusal(confirmed: bool) -> int | None:
    if confirmed:
        return None
    if not sys.stdin.isatty():
        print("Sin terminal para confirmar: añade --yes. No se ha cambiado nada", file=sys.stderr)
        return NEEDS_CONFIRMATION
    try:
        accepted = input("¿Continuar? [s/N] ").strip().lower() in ("s", "si", "sí")
    except EOFError:
        accepted = False
    if accepted:
        return None
    print("No se ha cambiado nada")
    return FAILED


def _size_of_database(file: Path) -> str:
    parts = (file, file.with_name(f"{file.name}-wal"))
    size = sum(part.stat().st_size for part in parts if part.exists())
    return f"{size / 1_000_000:.1f} MB".replace(".", ",")


def _retention(config_file: Path) -> str:
    try:
        days = load_content_days(config_file)
    except ConfigError as error:
        return f"no se borra ({error})"
    return "no caduca" if days == 0 else f"caduca a los {days} días"


def _cleanup_text(cleanup: CleanupState | None) -> str:
    if cleanup is None:
        return "desconocida"
    last = "ninguna" if cleanup.finished_at is None else _local_time(cleanup.finished_at)
    return last if cleanup.problem is None else f"{last}. {CLEANUP_PROBLEMS[cleanup.problem]}"


def _local_time(milliseconds: int) -> str:
    return f"{datetime.fromtimestamp(milliseconds / 1000):%Y-%m-%d %H:%M:%S}"


def _recorded(
    paths: Paths,
) -> tuple[dict[str, int] | None, int | None, CleanupState | None]:
    if not paths.database.exists():
        return {}, 0, CleanupState(None, None)
    try:
        with closing(Database(paths.database, access="read")) as database:
            since = int(time.time() * 1000) - DAY_MS
            return (
                database.last_call_by_agent(),
                database.count_gaps(since),
                database.last_cleanup(),
            )
    except (sqlite3.Error, OutdatedDatabase, NewerDatabase):
        return None, None, None
