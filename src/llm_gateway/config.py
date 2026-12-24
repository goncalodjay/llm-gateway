import os
import tomllib
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

DEFAULT_PORT = 8377
DEFAULT_UPSTREAMS = {"claude": "https://api.anthropic.com"}


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class Paths:
    config: Path
    data: Path
    state: Path

    @classmethod
    def from_environment(cls) -> Paths:
        def base(variable: str, default: str) -> Path:
            value = os.environ.get(variable, "")
            root = Path(value) if os.path.isabs(value) else Path.home() / default
            return root / "llm-gateway"

        return cls(
            config=base("XDG_CONFIG_HOME", ".config"),
            data=base("XDG_DATA_HOME", ".local/share"),
            state=base("XDG_STATE_HOME", ".local/state"),
        )

    @property
    def config_file(self) -> Path:
        return self.config / "config.toml"

    @property
    def database(self) -> Path:
        return self.data / "gateway.db"

    @property
    def log(self) -> Path:
        return self.state / "gateway.log"

    def create_private_directories(self) -> None:
        for directory in (self.config, self.data, self.state):
            directory.mkdir(parents=True, exist_ok=True)
            directory.chmod(0o700)


@dataclass(frozen=True)
class Config:
    port: int
    upstreams: dict[str, str]


def load_config(file: Path) -> Config:
    try:
        settings = tomllib.loads(file.read_text(encoding="utf-8"))
    except FileNotFoundError:
        settings = {}
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as error:
        raise ConfigError(f"{file} no es un TOML válido: {error}") from error

    port = settings.get("port", DEFAULT_PORT)
    if type(port) is not int or not 1 <= port <= 65535:
        raise ConfigError(f"{file}: port debe ser un número entre 1 y 65535")

    agents = settings.get("agents", {})
    if not isinstance(agents, dict):
        raise ConfigError(f"{file}: agents debe ser una tabla")
    return Config(
        port=port,
        upstreams={
            agent: _upstream(file, agent, agents.get(agent, {}), default)
            for agent, default in DEFAULT_UPSTREAMS.items()
        },
    )


def _upstream(file: Path, agent: str, settings: object, default: str) -> str:
    upstream = settings.get("upstream", default) if isinstance(settings, dict) else None
    if isinstance(upstream, str):
        parts = urlsplit(upstream)
        if parts.scheme in ("http", "https") and parts.hostname and not parts.query:
            return upstream.rstrip("/")
    raise ConfigError(f"{file}: agents.{agent}.upstream debe ser una dirección http o https")
