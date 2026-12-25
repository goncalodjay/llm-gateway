import base64
import json
from collections.abc import Mapping
from datetime import date, timedelta

from llm_gateway.api.errors import invalid_parameter
from llm_gateway.config import AGENTS
from llm_gateway.storage.search import BEFORE_ANY_MATCH, Position

DEFAULT_PERIOD = "7d"
ROLLING_DAYS = {"today": 1, "7d": 7, "30d": 30}
PERIODS = (*ROLLING_DAYS, "month")
DEFAULT_LIMIT = 50
LARGEST_LIMIT = 200
LONGEST_SEARCH = 1000

type Query = Mapping[str, str]


def read_period(query: Query, today: date) -> tuple[str, list[date]]:
    period = query.get("period", DEFAULT_PERIOD)
    if period not in PERIODS:
        raise invalid_parameter("period", f"debe ser uno de: {', '.join(PERIODS)}")
    count = ROLLING_DAYS.get(period, today.day)
    return period, [today - timedelta(days=ago) for ago in reversed(range(count))]


def read_agent(query: Query) -> str | None:
    agent = query.get("agent")
    if agent is not None and agent not in AGENTS:
        raise invalid_parameter("agent", f"debe ser uno de: {', '.join(AGENTS)}")
    return agent


def read_limit(query: Query) -> int:
    text = query.get("limit", str(DEFAULT_LIMIT))
    limit = int(text) if text.isascii() and text.isdigit() and len(text) <= 3 else 0
    if not 1 <= limit <= LARGEST_LIMIT:
        raise invalid_parameter("limit", f"debe ser un número entre 1 y {LARGEST_LIMIT}")
    return limit


def read_turn_page(query: Query) -> tuple[int, int | None]:
    text = query.get("after", "0")
    if not (text.isascii() and text.isdigit() and len(text) <= 9):
        raise invalid_parameter("after", "debe ser el número de una consulta, o 0")
    return int(text), read_limit(query) if "limit" in query else None


def read_search(query: Query) -> str:
    text = query.get("q", "").encode("utf-8", "replace").decode()
    if not text.strip() or len(text) > LONGEST_SEARCH:
        raise invalid_parameter("q", f"debe tener entre 1 y {LONGEST_SEARCH} caracteres")
    return text


def read_cursor(query: Query) -> Position:
    if "cursor" not in query:
        return BEFORE_ANY_MATCH
    try:
        moment, identifier = json.loads(base64.urlsafe_b64decode(query["cursor"]))
        if type(moment) is int and abs(moment) < 2**63 and isinstance(identifier, str):
            return moment, identifier.encode().decode()
    except (ValueError, TypeError, RecursionError):
        pass
    raise invalid_parameter("cursor", "no es válido; usa el next_cursor de la página anterior")


def write_cursor(position: Position) -> str:
    return base64.urlsafe_b64encode(json.dumps(position).encode()).decode()
