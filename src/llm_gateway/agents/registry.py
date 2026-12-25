import contextlib
import fcntl
import json
import logging
from collections.abc import Iterator, Mapping
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any

from llm_gateway.config import DEFAULT_UPSTREAMS, OPENCODE_GO
from llm_gateway.files import replace_file

OPENAI_API = DEFAULT_UPSTREAMS["codex"]
CHATGPT = "https://chatgpt.com/backend-api/codex"
CHATGPT_LOGIN = "chatgpt-account-id"
OPENCODE_GO_WITHOUT_VERSION = OPENCODE_GO.removesuffix("/v1")

log = logging.getLogger(__name__)


class DamagedRegistry(Exception):
    pass


class UnknownDestination(Exception):
    pass


@dataclass(frozen=True)
class Connection:
    agent: str
    profile: str
    file: str
    written: tuple[str, ...]
    previous: str | None
    created_sections: int
    created_file: bool


@dataclass(frozen=True)
class Connections:
    items: tuple[Connection, ...] = ()
    destinations: Mapping[str, str] = field(default_factory=dict)

    def find(self, agent: str, file: str) -> Connection | None:
        found = (item for item in self.items if (item.agent, item.file) == (agent, file))
        return next(found, None)

    def adding(self, connection: Connection, destination: str | None) -> Connections:
        others = {name: url for name, url in self.destinations.items() if name != connection.agent}
        if destination is not None:
            others[connection.agent] = destination
        kept = self.without(connection)
        return Connections((*kept.items, connection), others)

    def without(self, connection: Connection) -> Connections:
        place = (connection.agent, connection.file)
        kept = tuple(item for item in self.items if (item.agent, item.file) != place)
        return replace(self, items=kept)


class Registry:
    def __init__(self, file: Path) -> None:
        self._file = file

    def load(self) -> Connections:
        try:
            saved = json.loads(self._file.read_text(encoding="utf-8"))
            return Connections(
                tuple(_connection(item) for item in saved["connections"]),
                dict(saved["destinations"]),
            )
        except FileNotFoundError:
            return Connections()
        except (ValueError, KeyError, TypeError) as error:
            raise DamagedRegistry(
                f"{self._file} está dañado. Hay copias de la configuración original en"
                f" {self._file.parent / 'backups'}"
            ) from error

    def save(self, connections: Connections) -> None:
        saved = {
            "connections": [asdict(item) for item in connections.items],
            "destinations": dict(connections.destinations),
        }
        replace_file(self._file, json.dumps(saved, indent=2).encode())

    @contextlib.contextmanager
    def locked(self) -> Iterator[None]:
        with self._file.with_suffix(".lock").open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield


def _connection(saved: dict[str, Any]) -> Connection:
    fields = saved | {"written": tuple(saved["written"])}
    if "created_section" in fields:
        fields["created_sections"] = int(fields.pop("created_section"))
    return Connection(**fields)


class Destinations:
    def __init__(self, configured: Mapping[str, str], file: Path) -> None:
        self._configured = configured
        self._file = file
        self._seen: tuple[int, int] | None = None
        self._connected: Mapping[str, str] | None = None

    def of(self, agent: str, headers: Mapping[str, str]) -> str | None:
        if agent not in self._configured:
            return None
        self._refresh()
        if self._connected is None:
            raise UnknownDestination
        chosen = self._connected.get(agent, self._configured[agent])
        if chosen == OPENAI_API and CHATGPT_LOGIN in headers:
            return CHATGPT
        if chosen == OPENCODE_GO_WITHOUT_VERSION:
            return OPENCODE_GO
        return chosen

    def _refresh(self) -> None:
        try:
            status = self._file.stat()
            seen = (status.st_ino, status.st_mtime_ns)
            if seen == self._seen:
                return
            self._connected = Registry(self._file).load().destinations
            self._seen = seen
        except FileNotFoundError:
            if self._connected is None:
                self._connected = {}
        except (DamagedRegistry, OSError) as error:
            log.error("No se pudo leer el destino de los agentes: %s", error)
