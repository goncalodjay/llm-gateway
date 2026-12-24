from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from llm_gateway.pricing.rates import PICOUSD_PER_USD


@dataclass(frozen=True)
class Subscription:
    name: str
    agents: tuple[str, ...]
    amount: Decimal
    currency: str
    since: date
    until: date | None = None


@dataclass(frozen=True)
class AgentCost:
    picousd: int
    unpriced_calls: int


@dataclass(frozen=True)
class RealSpend:
    configured: bool
    subscriptions: tuple[Subscription, ...]
    metered: Mapping[str, AgentCost]
    totals: Mapping[str, Decimal]


@dataclass(frozen=True)
class Month:
    year: int
    month: int

    @property
    def first_day(self) -> date:
        return date(self.year, self.month, 1)

    @property
    def next(self) -> Month:
        return Month(self.year + self.month // 12, self.month % 12 + 1)

    def milliseconds(self) -> tuple[int, int]:
        return _local_midnight_ms(self.first_day), _local_midnight_ms(self.next.first_day)

    def overlaps(self, subscription: Subscription) -> bool:
        return subscription.since < self.next.first_day and (
            subscription.until is None or subscription.until >= self.first_day
        )


def real_spend(
    month: Month,
    subscriptions: tuple[Subscription, ...],
    metered_agents: frozenset[str],
    costs: Mapping[str, AgentCost],
) -> RealSpend:
    current = tuple(item for item in subscriptions if month.overlaps(item))
    metered = {agent: cost for agent, cost in costs.items() if agent in metered_agents}
    totals: defaultdict[str, Decimal] = defaultdict(Decimal)
    for item in current:
        totals[item.currency] += item.amount
    if metered:
        picousd = sum(cost.picousd for cost in metered.values())
        totals["USD"] += Decimal(picousd) / PICOUSD_PER_USD
    return RealSpend(
        configured=bool(subscriptions or metered_agents),
        subscriptions=current,
        metered=metered,
        totals=dict(totals),
    )


def _local_midnight_ms(day: date) -> int:
    return int(datetime(day.year, day.month, day.day).astimezone().timestamp() * 1000)
