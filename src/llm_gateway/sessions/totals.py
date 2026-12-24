from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

SUMMED_TOKENS = (
    "input_tokens",
    "cache_read_tokens",
    "cache_write_5m_tokens",
    "cache_write_1h_tokens",
    "output_tokens",
)


@dataclass(frozen=True)
class Totals:
    calls: int
    cost_picousd: int | None
    calls_without_cost: int
    tokens: Mapping[str, int | None]
    calls_without_tokens: int


def totals_of(calls: Iterable[Mapping[str, Any]]) -> Totals:
    counted = [call for call in calls if call["kind"] == "inference"]
    return Totals(
        calls=len(counted),
        cost_picousd=_sum(counted, "cost_picousd"),
        calls_without_cost=sum(call["cost_picousd"] is None for call in counted),
        tokens={name: _sum(counted, name) for name in SUMMED_TOKENS},
        calls_without_tokens=sum(
            call["input_tokens"] is None or call["output_tokens"] is None for call in counted
        ),
    )


def _sum(calls: list[Mapping[str, Any]], name: str) -> int | None:
    known = [call[name] for call in calls if call[name] is not None]
    return sum(known) if known or not calls else None


def added(parts: Iterable[Totals]) -> Totals:
    counted = [part for part in parts if part.calls]

    def total(values: Iterable[int | None]) -> int | None:
        known = [value for value in values if value is not None]
        return sum(known) if known or not counted else None

    return Totals(
        calls=sum(part.calls for part in counted),
        cost_picousd=total(part.cost_picousd for part in counted),
        calls_without_cost=sum(part.calls_without_cost for part in counted),
        tokens={name: total(part.tokens[name] for part in counted) for name in SUMMED_TOKENS},
        calls_without_tokens=sum(part.calls_without_tokens for part in counted),
    )
