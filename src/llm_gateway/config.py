import os
import re
import tomllib
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from llm_gateway.pricing.rates import exact_decimal
from llm_gateway.pricing.spend import Subscription

DEFAULT_PORT = 8377
DEFAULT_CONTENT_DAYS = 60
AGENTS = ("claude", "codex", "opencode", "hermes", "pi")
CURRENCY = re.compile("[A-Z]{3}")
OPENCODE_GO = "https://opencode.ai/zen/go/v1"
DEFAULT_UPSTREAMS = {
    "claude": "https://api.anthropic.com",
    "codex": "https://api.openai.com/v1",
    "opencode": OPENCODE_GO,
    "hermes": OPENCODE_GO,
    "pi": OPENCODE_GO,
}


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
    def rates_file(self) -> Path:
        return self.config / "rates.toml"

    @property
    def database(self) -> Path:
        return self.data / "gateway.db"

    @property
    def log(self) -> Path:
        return self.state / "gateway.log"

    @property
    def connections(self) -> Path:
        return self.state / "connections.json"

    @property
    def api_token(self) -> Path:
        return self.state / "api-token"

    @property
    def backups(self) -> Path:
        return self.state / "backups"

    def create_private_directories(self) -> None:
        for directory in (self.config, self.data, self.state):
            directory.mkdir(parents=True, exist_ok=True)
            directory.chmod(0o700)


@dataclass(frozen=True)
class Config:
    port: int
    upstreams: dict[str, str]
    subscriptions: tuple[Subscription, ...] = ()
    metered_agents: frozenset[str] = frozenset()


def load_content_days(file: Path) -> int:
    retention = _read_settings(file).get("retention", {})
    days = (
        retention.get("content_days", DEFAULT_CONTENT_DAYS) if isinstance(retention, dict) else None
    )
    if type(days) is not int or days < 0:
        raise ConfigError(f"{file}: retention.content_days debe ser un número de días, o 0")
    return days


def _read_settings(file: Path) -> dict[str, Any]:
    try:
        return tomllib.loads(file.read_text(encoding="utf-8"), parse_float=exact_decimal)
    except FileNotFoundError:
        return {}
    except ValueError as error:
        raise ConfigError(f"{file} no es un TOML válido: {error}") from error


def load_config(file: Path) -> Config:
    settings = _read_settings(file)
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
        subscriptions=_subscriptions(file, settings.get("subscriptions", [])),
        metered_agents=frozenset(
            agent for agent in AGENTS if _billing(file, agent, agents.get(agent, {})) == "api"
        ),
    )


def _billing(file: Path, agent: str, settings: object) -> str:
    billing = settings.get("billing", "subscription") if isinstance(settings, dict) else None
    if billing in ("subscription", "api"):
        return billing
    raise ConfigError(f'{file}: agents.{agent}.billing debe ser "subscription" o "api"')


def _subscriptions(file: Path, items: object) -> tuple[Subscription, ...]:
    if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
        raise ConfigError(f"{file}: subscriptions debe ser una lista de tablas")
    return tuple(
        _subscription(f"{file}: subscriptions[{number}]", item) for number, item in enumerate(items)
    )


def _subscription(key: str, item: dict[str, Any]) -> Subscription:
    name, agents, currency = item.get("name"), item.get("agents"), item.get("currency")
    if not isinstance(name, str) or not name:
        raise ConfigError(f"{key}.name debe ser un texto")
    if not isinstance(agents, list) or not agents or not all(agent in AGENTS for agent in agents):
        raise ConfigError(f"{key}.agents debe tener uno o más de: {', '.join(AGENTS)}")
    if not isinstance(currency, str) or not CURRENCY.fullmatch(currency):
        raise ConfigError(f"{key}.currency debe ser un código de tres letras, como EUR")
    since = _date(f"{key}.since", item.get("since"))
    until = _date(f"{key}.until", item["until"]) if "until" in item else None
    if until is not None and until < since:
        raise ConfigError(f"{key}.until no puede ser anterior a since")
    amount = _money(f"{key}.amount", item.get("amount"))
    return Subscription(name, tuple(agents), amount, currency, since, until)


def _money(key: str, value: object) -> Decimal:
    try:
        amount = Decimal(value) if type(value) in (str, int, Decimal) else None
    except InvalidOperation:
        amount = None
    if amount is None or not amount.is_finite() or amount < 0:
        raise ConfigError(f'{key} debe ser un importe, como "100.00"')
    return amount


def _date(key: str, value: object) -> date:
    if type(value) is date:
        return value
    try:
        return date.fromisoformat(value if isinstance(value, str) else "")
    except ValueError:
        raise ConfigError(f"{key} debe ser una fecha, como 2026-01-31") from None


def _upstream(file: Path, agent: str, settings: object, default: str) -> str:
    upstream = settings.get("upstream", default) if isinstance(settings, dict) else None
    valid = valid_upstream(upstream)
    if valid is None:
        raise ConfigError(f"{file}: agents.{agent}.upstream debe ser una dirección http o https")
    return valid


def valid_upstream(address: object) -> str | None:
    if not isinstance(address, str):
        return None
    try:
        parts = urlsplit(address)
    except ValueError:
        return None
    usable = parts.scheme in ("http", "https") and parts.hostname and not parts.query
    return address.rstrip("/") if usable else None
