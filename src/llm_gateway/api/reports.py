from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from typing import Any

from llm_gateway.api.errors import ApiError, not_found
from llm_gateway.api.parameters import (
    Query,
    read_agent,
    read_cursor,
    read_limit,
    read_period,
    read_search,
    read_turn_page,
    write_cursor,
)
from llm_gateway.config import AGENTS
from llm_gateway.formats.breakdown import PART_NAMES
from llm_gateway.local_days import day_limits_ms
from llm_gateway.pricing.spend import Month, Subscription, real_spend
from llm_gateway.sessions.totals import added
from llm_gateway.storage.database import HASH_DIGITS, DamagedContent, Table
from llm_gateway.storage.reading import Interval, ReadingDatabase, Usage
from llm_gateway.storage.search import BEFORE_ANY_MATCH, EXCERPT_CHARACTERS, Position
from llm_gateway.views import (
    call_view,
    content_of,
    cost_view,
    date_view,
    expiry_message,
    session_summary,
    session_view,
    totals_view,
    turn_place,
    turn_view,
)

SHORTEST_HASH = 4
LONGEST_HASH = 40
SESSIONS_OF_AN_AGENT = 20
MOST_CANDIDATES = 20
NAMES: dict[Table, str] = {"calls": "call", "turns": "turn", "sessions": "session"}

type Path = Mapping[str, str]


@dataclass(frozen=True)
class Billing:
    subscriptions: tuple[Subscription, ...]
    metered_agents: frozenset[str]


def summary(database: ReadingDatabase, billing: Billing, query: Query) -> Any:
    today = date.today()
    period, days = read_period(query, today)
    during = _interval(days)
    agents = database.usage_by_agent(during)
    return {
        "period": period,
        "from": days[0].isoformat(),
        "to": days[-1].isoformat(),
        "total": _usage_view(_all_usage(agents)),
        "agents": [{"agent": agent, **_usage_view(usage)} for agent, usage in _costliest(agents)],
        "real_spend": _real_spend(database, billing, Month(today.year, today.month)),
        "recording_gaps": database.count_gaps(during.start_ms),
    }


def agent_detail(database: ReadingDatabase, path: Path, query: Query) -> Any:
    agent = path["agent"]
    if agent not in AGENTS:
        raise not_found(f"No existe el agente {agent}")
    period, days = read_period(query, date.today())
    during = _interval(days)
    models = database.usage_by_model(during, agent)
    sessions, _ = _session_page(database, agent, BEFORE_ANY_MATCH, SESSIONS_OF_AN_AGENT)
    return {
        "agent": agent,
        "period": period,
        "from": days[0].isoformat(),
        "to": days[-1].isoformat(),
        "total": _usage_view(_all_usage(models)),
        "days": [
            {
                "date": day.isoformat(),
                **_usage_view(_all_usage(database.usage_by_model(_interval([day]), agent))),
            }
            for day in days
        ],
        "models": [{"model": model, **_usage_view(usage)} for model, usage in _costliest(models)],
        "median_duration_ms": database.median("duration_ms", during, agent),
        "median_first_token_ms": database.median("first_token_ms", during, agent),
        "sessions": sessions,
    }


def sessions(database: ReadingDatabase, query: Query) -> Any:
    agent, after, limit = read_agent(query), read_cursor(query), read_limit(query)
    page, next_cursor = _session_page(database, agent, after, limit)
    return {"sessions": page, "next_cursor": next_cursor}


def session(database: ReadingDatabase, path: Path, query: Query) -> Any:
    after, limit = read_turn_page(query)
    found = _only_match(database, "sessions", path["id"])
    return session_view(database, found, after=after, limit=limit)


def turn(database: ReadingDatabase, path: Path) -> Any:
    return turn_view(database, _only_match(database, "turns", path["id"]))


def call(database: ReadingDatabase, path: Path) -> Any:
    found = _only_match(database, "calls", path["id"])
    try:
        content = content_of(database, found)
    except DamagedContent:
        content = None
    return call_view(database, found, content)


def part(database: ReadingDatabase, path: Path) -> Any:
    name = path["part"]
    if name not in PART_NAMES:
        raise not_found(f"No existe la parte {name}; las partes son {', '.join(PART_NAMES)}")
    found = _only_match(database, "calls", path["id"])
    content = content_of(database, found)
    if content is None:
        expired_at = found["content_expired_at"]
        raise ApiError(
            410, "content_expired", expiry_message(expired_at), expired_at=date_view(expired_at)
        )
    return {"id": found["id"], "part": name, "content": content.parts.get(name)}


def search(database: ReadingDatabase, query: Query) -> Any:
    text, agent = read_search(query), read_agent(query)
    after, limit = read_cursor(query), read_limit(query)
    by_hash = _matches_by_hash(database, text.strip().lower(), agent)
    waiting = _after_hash(by_hash, after)
    results = waiting[:limit]
    if results:
        after = (BEFORE_ANY_MATCH[0], results[-1]["id"])
    found = database.find_text(
        text,
        agent=agent,
        after=after,
        excluded_calls=[result["id"] for result in by_hash],
        limit=limit - len(results) + 1,
    )
    page = found[: limit - len(results)]
    excerpts = database.excerpts(text, page)
    results += [
        {
            "type": "call",
            "id": match.call_id,
            "agent": match.agent,
            "started_at": date_view(match.started_at),
            "excerpt": excerpts.get(match.document_id),
        }
        for match in page
    ]
    last = page[-1].position if page else after
    more = len(waiting) > limit or len(found) > len(page)
    return {"results": results, "next_cursor": write_cursor(last) if more else None}


def _after_hash(by_hash: list[dict[str, Any]], after: Position) -> list[dict[str, Any]]:
    moment, last_id = after
    if after == BEFORE_ANY_MATCH:
        return by_hash
    ids = [result["id"] for result in by_hash]
    if moment != BEFORE_ANY_MATCH[0] or last_id not in ids:
        return []
    return by_hash[ids.index(last_id) + 1 :]


def _matches_by_hash(
    database: ReadingDatabase, text: str, agent: str | None
) -> list[dict[str, Any]]:
    if not _is_hash(text):
        return []
    results = []
    for table, name in NAMES.items():
        for row in database.find(table, text):
            owner = row["agent"] if "agent" in row else database.agent_of_turn(row["id"])
            if agent in (None, owner):
                excerpt = row.get("user_text")
                result = {
                    "type": name,
                    "id": row["id"],
                    "agent": owner,
                    "started_at": date_view(row["started_at"]),
                    "excerpt": excerpt and excerpt[:EXCERPT_CHARACTERS],
                }
                if table == "turns":
                    result |= turn_place(database, row)
                results.append(result)
    return results


def _is_hash(text: str) -> bool:
    return SHORTEST_HASH <= len(text) <= LONGEST_HASH and HASH_DIGITS.issuperset(text)


def _only_match(database: ReadingDatabase, table: Table, id_prefix: str) -> dict[str, Any]:
    id_prefix = id_prefix.lower()
    found = database.find(table, id_prefix) if _is_hash(id_prefix) else []
    if not found:
        raise not_found(f"No hay ningún elemento que empiece por {id_prefix}")
    if len(found) > 1:
        raise ApiError(
            409,
            "ambiguous",
            f"Hay {len(found)} elementos que empiezan por {id_prefix}",
            candidates=[row["id"] for row in found[:MOST_CANDIDATES]],
        )
    return found[0]


def _session_page(
    database: ReadingDatabase, agent: str | None, after: Position, limit: int
) -> tuple[list[dict[str, Any]], str | None]:
    found = database.latest_sessions(agent, after, limit + 1)
    page = found[:limit]
    views = [
        {
            **session_summary(row),
            "turn_count": row["turn_count"],
            **totals_view(database.totals_of_session(row["id"])),
        }
        for row in page
    ]
    if len(found) == len(page):
        return views, None
    return views, write_cursor((page[-1]["started_at"], page[-1]["id"]))


def _interval(days: list[date]) -> Interval:
    return Interval(day_limits_ms(days[0])[0], day_limits_ms(days[-1])[1])


def _all_usage(groups: Mapping[Any, Usage]) -> Usage:
    return Usage(
        added(usage.totals for usage in groups.values()),
        errors=sum(usage.errors for usage in groups.values()),
        unparsed_calls=sum(usage.unparsed_calls for usage in groups.values()),
    )


def _usage_view(usage: Usage) -> dict[str, Any]:
    return {
        **totals_view(usage.totals),
        "errors": usage.errors,
        "unparsed_calls": usage.unparsed_calls,
    }


def _costliest(groups: Mapping[Any, Usage]) -> list[tuple[Any, Usage]]:
    return sorted(
        groups.items(), key=lambda item: (-(item[1].totals.cost_picousd or 0), item[0] or "")
    )


def _real_spend(database: ReadingDatabase, billing: Billing, month: Month) -> dict[str, Any]:
    costs = database.cost_by_agent(*month.milliseconds())
    spend = real_spend(month, billing.subscriptions, billing.metered_agents, costs)
    return {
        "month": f"{month.year}-{month.month:02d}",
        "configured": spend.configured,
        "subscriptions": [
            {
                "name": item.name,
                "agents": list(item.agents),
                "amount": f"{item.amount:f}",
                "currency": item.currency,
            }
            for item in spend.subscriptions
        ],
        "metered": [
            {"agent": agent, "cost": cost_view(cost.picousd, cost.unpriced_calls)}
            for agent, cost in sorted(spend.metered.items())
        ],
        "totals": [
            {"currency": currency, "amount": f"{amount:f}"}
            for currency, amount in sorted(spend.totals.items())
        ],
    }
