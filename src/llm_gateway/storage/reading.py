import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from llm_gateway.sessions.totals import SUMMED_TOKENS, Totals
from llm_gateway.storage.database import DamagedContent, Database
from llm_gateway.storage.search import Match, Position, excerpts, find_text

MODEL = "coalesce(response_model, requested_model)"
ENDED_INFERENCE = "kind = 'inference' AND outcome != 'in_progress'"
TOTALS = f"""
    count(*), sum(cost_picousd), coalesce(sum(cost_picousd IS NULL), 0),
    {", ".join(f"sum({name})" for name in SUMMED_TOKENS)},
    coalesce(sum(input_tokens IS NULL OR output_tokens IS NULL), 0)
"""

type Latency = Literal["duration_ms", "first_token_ms"]


@dataclass(frozen=True)
class Usage:
    totals: Totals
    errors: int
    unparsed_calls: int


@dataclass(frozen=True)
class Interval:
    start_ms: int
    end_ms: int


class ReadingDatabase(Database):
    def __init__(self, file: Path) -> None:
        super().__init__(file, access="read")
        try:
            self._connection.execute("BEGIN")
        except sqlite3.Error:
            self.close()
            raise

    def usage_by_agent(self, during: Interval) -> dict[str, Usage]:
        return self._usage("agent", during, None)

    def usage_by_model(self, during: Interval, agent: str) -> dict[str | None, Usage]:
        return self._usage(MODEL, during, agent)

    def _usage(self, group: str, during: Interval, agent: str | None) -> dict[Any, Usage]:
        rows = self._connection.execute(
            f"SELECT {group}, sum(outcome IN ('provider_error', 'gateway_error')),"
            f" coalesce(sum(interpreted = 0 AND breakdown_pending = 0), 0), {TOTALS}"
            f" FROM calls INDEXED BY calls_usage WHERE {ENDED_INFERENCE}"
            " AND started_at >= :start AND started_at < :end"
            f" AND (:agent IS NULL OR agent = :agent) GROUP BY {group}",
            {"start": during.start_ms, "end": during.end_ms, "agent": agent},
        )
        return {
            key: Usage(_totals(totals), errors, unparsed)
            for key, errors, unparsed, *totals in rows
        }

    def median(self, latency: Latency, during: Interval, agent: str) -> int | None:
        (median,) = self._connection.execute(
            f"WITH known AS (SELECT {latency} AS value FROM calls INDEXED BY calls_usage"
            f" WHERE {ENDED_INFERENCE}"
            " AND outcome = 'ok' AND agent = ? AND started_at >= ? AND started_at < ?"
            f" AND {latency} IS NOT NULL)"
            " SELECT avg(value) FROM (SELECT value FROM known ORDER BY value"
            " LIMIT 2 - (SELECT count(*) FROM known) % 2"
            " OFFSET (SELECT (count(*) - 1) / 2 FROM known))",
            (agent, during.start_ms, during.end_ms),
        ).fetchone()
        return None if median is None else round(median)

    def latest_sessions(
        self, agent: str | None, before: Position, limit: int
    ) -> list[dict[str, Any]]:
        return self._rows(
            "SELECT *, (SELECT count(*) FROM turns WHERE session_id = sessions.id) AS turn_count"
            " FROM sessions WHERE (:agent IS NULL OR agent = :agent)"
            " AND (started_at, id) < (:started_at, :id)"
            " ORDER BY started_at DESC, id DESC LIMIT :limit",
            {"agent": agent, "started_at": before[0], "id": before[1], "limit": limit},
        )

    def agent_of_turn(self, turn_id: str) -> str:
        (agent,) = self._connection.execute(
            "SELECT agent FROM sessions JOIN turns ON session_id = sessions.id WHERE turns.id = ?",
            (turn_id,),
        ).fetchone()
        return agent

    def totals_of_session(self, session_id: str) -> Totals:
        return _totals(
            self._connection.execute(
                f"SELECT {TOTALS} FROM calls WHERE session_id = ? AND {ENDED_INFERENCE}",
                (session_id,),
            ).fetchone()
        )

    def find_text(self, text: str, **options: Any) -> list[Match]:
        return find_text(self._connection, text, **options)

    def excerpts(self, text: str, matches: list[Match]) -> dict[int, str]:
        try:
            return excerpts(self._connection, self._read_blob, text, matches)
        except DamagedContent:
            return {}


def _totals(row: Any) -> Totals:
    calls, cost, without_cost, *tokens, without_tokens = row
    nothing = 0 if calls == 0 else None
    return Totals(
        calls=calls,
        cost_picousd=nothing if cost is None else cost,
        calls_without_cost=without_cost,
        tokens={
            name: nothing if count is None else count for name, count in zip(SUMMED_TOKENS, tokens)
        },
        calls_without_tokens=without_tokens,
    )
