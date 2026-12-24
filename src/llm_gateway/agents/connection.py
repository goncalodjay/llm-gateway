import contextlib
import hashlib
import json
import os
import stat
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from llm_gateway.agents.claude_code import ADAPTERS, ClaudeCode
from llm_gateway.agents.json_text import UnexpectedShape
from llm_gateway.agents.registry import Connection, Connections, DamagedRegistry, Registry
from llm_gateway.config import Config, Paths, valid_upstream
from llm_gateway.files import PRIVATE, replace_file

type State = Literal["connected", "old_address", "disconnected", "modified", "unreadable"]
type Ending = Literal["restored", "already_restored", "changed_by_user", "file_missing"]


class CannotChange(Exception):
    pass


@dataclass(frozen=True)
class Change:
    connection: Connection
    text: str | None
    new_text: str
    current: str | None
    address: str
    destination: str | None


@dataclass(frozen=True)
class ProfileState:
    agent: str
    profile: str
    state: State


class AgentConnections:
    def __init__(self, paths: Paths, config: Config) -> None:
        self._paths = paths
        self._config = config
        self._registry = Registry(paths.connections)

    def plan(self, agent: str, profile: Path) -> Change | None:
        adapter = ADAPTERS[agent]
        if not profile.is_dir():
            raise CannotChange(f"No existe el perfil {profile}")
        file = _real_file(adapter, profile)
        text = _read(file)
        saved = self._load()
        known = saved.find(agent, str(file))
        address = self._address(agent)
        current = _current(adapter, file, text)
        value = _address_in(adapter, file, current)

        if known is not None and value == address and address in known.written:
            return None
        original = text if text is not None else adapter.empty_file
        if known is not None and (value in known.written or self._is_this_gateway(value)):
            connection = replace(known, written=(*known.written, address))
        else:
            connection = Connection(
                agent=agent,
                profile=str(profile),
                file=str(file),
                written=(address,),
                previous=None if self._is_this_gateway(value) else current,
                created_section=not adapter.has_section(original),
                created_file=text is None,
            )
        destination = self._destination(connection)
        self._require_same_destination(saved.without(connection), connection, destination)
        return Change(
            connection=connection,
            text=text,
            new_text=adapter.write(original, adapter.literal(address)),
            current=current,
            address=address,
            destination=destination,
        )

    def connect(self, change: Change) -> None:
        self._paths.create_private_directories()
        with self._registry.locked():
            if self.plan(change.connection.agent, Path(change.connection.profile)) != change:
                raise CannotChange("La configuración cambió mientras tanto. Repite el comando")
            before = self._load()
            file = Path(change.connection.file)
            starts_now = len(change.connection.written) == 1
            if change.text is not None and starts_now:
                self._keep_copy(change.connection, change.text)
            self._registry.save(before.adding(change.connection, change.destination))
            try:
                replace_file(file, change.new_text.encode(), _mode(file))
            except OSError:
                self._registry.save(before)
                raise

    def connected(self) -> tuple[Connection, ...]:
        found = {(item.agent, item.file): item for item in self._load().items}
        for agent, adapter in ADAPTERS.items():
            for profile in adapter.profiles():
                with contextlib.suppress(CannotChange, OSError):
                    if connection := self.find(agent, profile):
                        found.setdefault((agent, connection.file), connection)
        return tuple(found.values())

    def find(self, agent: str, profile: Path) -> Connection | None:
        adapter = ADAPTERS[agent]
        file = _real_file(adapter, profile)
        if known := self._load().find(agent, str(file)):
            return known
        text = _read(file)
        if not self._is_this_gateway(_address_in(adapter, file, _current(adapter, file, text))):
            return None
        return Connection(
            agent=agent,
            profile=str(profile),
            file=str(file),
            written=(str(adapter.address(adapter.read(text))),),
            previous=None,
            created_section=False,
            created_file=False,
        )

    def disconnect(self, connection: Connection) -> Ending:
        self._paths.create_private_directories()
        with self._registry.locked():
            ending = _restore(connection)
            self._registry.save(self._load().without(connection))
        return ending

    def states(self) -> list[ProfileState]:
        saved = self._load()
        rows = []
        for agent, adapter in ADAPTERS.items():
            recorded = [Path(item.profile) for item in saved.items if item.agent == agent]
            profiles = adapter.profiles()
            files = {_real_file(adapter, profile) for profile in profiles}
            profiles += [item for item in recorded if _real_file(adapter, item) not in files]
            rows += [
                ProfileState(agent, str(profile), self._state(saved, agent, profile))
                for profile in profiles
            ]
        return rows

    def _state(self, saved: Connections, agent: str, profile: Path) -> State:
        adapter = ADAPTERS[agent]
        file = _real_file(adapter, profile)
        known = saved.find(agent, str(file))
        try:
            value = _address_in(adapter, file, _current(adapter, file, _read(file)))
        except (CannotChange, OSError):
            return "unreadable"
        if value == self._address(agent):
            return "connected"
        if known is not None:
            return "old_address" if value in known.written else "modified"
        return "connected" if self._is_this_gateway(value) else "disconnected"

    def _load(self) -> Connections:
        try:
            return self._registry.load()
        except DamagedRegistry as error:
            raise CannotChange(str(error)) from error

    def _address(self, agent: str) -> str:
        return f"http://127.0.0.1:{self._config.port}/{agent}"

    def _is_this_gateway(self, address: object) -> bool:
        if not isinstance(address, str):
            return False
        try:
            parts = urlsplit(address)
            return (
                parts.hostname in ("127.0.0.1", "localhost") and parts.port == self._config.port
            )
        except ValueError:
            return False

    def _destination(self, connection: Connection) -> str | None:
        previous = ADAPTERS[connection.agent].address(connection.previous)
        if previous is None or previous == "":
            return None
        upstream = valid_upstream(previous)
        if upstream is None:
            raise CannotChange(
                f"{connection.file}: la dirección actual no es http o https, así que el gateway"
                " no puede reenviarle las llamadas"
            )
        return upstream

    def _require_same_destination(
        self, others: Connections, connection: Connection, destination: str | None
    ) -> None:
        default = self._config.upstreams[connection.agent]
        for other in others.items:
            if other.agent != connection.agent:
                continue
            theirs = self._destination(other) or default
            if theirs != (destination or default):
                raise CannotChange(
                    f"{other.profile} ya está conectado y sus llamadas van a {theirs}; las de"
                    f" {connection.profile} irían a {destination or default}. El gateway solo"
                    f" admite un destino por agente: desconecta antes el otro perfil"
                )

    def _keep_copy(self, connection: Connection, text: str) -> None:
        self._paths.backups.mkdir(mode=0o700, exist_ok=True)
        place = hashlib.sha256(connection.file.encode()).hexdigest()[:12]
        replace_file(self._paths.backups / f"{connection.agent}-{place}.json", text.encode())


def _restore(connection: Connection) -> Ending:
    adapter = ADAPTERS[connection.agent]
    file = Path(connection.file)
    text = _read(file)
    if text is None:
        return "file_missing"
    current = _current(adapter, file, text)
    if adapter.address(current) not in connection.written:
        return "already_restored" if current == connection.previous else "changed_by_user"
    if connection.previous is None:
        text = adapter.remove(text, created_section=connection.created_section)
    else:
        text = adapter.write(text, connection.previous)
    if connection.created_file and adapter.is_empty(text):
        file.unlink()
    else:
        replace_file(file, text.encode(), _mode(file))
    return "restored"


def _real_file(adapter: ClaudeCode, profile: Path) -> Path:
    return Path(os.path.realpath(adapter.file_of(profile)))


def _read(file: Path) -> str | None:
    try:
        return file.read_bytes().decode()
    except FileNotFoundError:
        return None
    except UnicodeDecodeError:
        raise CannotChange(f"{file} no es un archivo de texto UTF-8") from None


def _current(adapter: ClaudeCode, file: Path, text: str | None) -> str | None:
    try:
        return None if text is None else adapter.read(text)
    except json.JSONDecodeError as error:
        raise CannotChange(f"{file} no es un JSON válido (línea {error.lineno})") from None
    except (UnexpectedShape, RecursionError, ValueError):
        raise CannotChange(f"{file} no tiene la forma esperada") from None


def _address_in(adapter: ClaudeCode, file: Path, literal: str | None) -> str | None:
    address = adapter.address(literal)
    if address is None or isinstance(address, str):
        return address
    raise CannotChange(f"{file}: {adapter.setting} debe ser un texto")


def _mode(file: Path) -> int:
    try:
        return stat.S_IMODE(file.stat().st_mode)
    except FileNotFoundError:
        return PRIVATE
