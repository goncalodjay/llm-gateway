from collections.abc import Mapping
from dataclasses import asdict, dataclass
from decimal import Decimal
from typing import Any, Literal

from llm_gateway.formats.breakdown import Breakdown
from llm_gateway.pricing.rates import PICOUSD_PER_USD, ModelRates, Prices, Rates

US_INFERENCE_MULTIPLIER = Decimal("1.1")
LARGEST_STORABLE_COST = 2**63 - 1

type MissingCost = Literal["no_rate", "unknown_tokens"]


@dataclass(frozen=True)
class AppliedRate:
    model: str
    speed: Literal["standard", "fast"]
    above_prompt_tokens: int | None
    inference_geo: str | None
    picousd_per_token: Prices
    picousd_per_web_search: int | None


@dataclass(frozen=True)
class Cost:
    picousd: int | None = None
    missing: MissingCost | None = None
    rate: AppliedRate | None = None

    @property
    def rate_data(self) -> dict[str, Any] | None:
        return None if self.rate is None else asdict(self.rate)


def cost_of(breakdown: Breakdown, rates: Rates) -> Cost:
    tokens = breakdown.tokens
    prompt_tokens = tokens.input_total
    if prompt_tokens is None or tokens.output_tokens is None:
        return Cost(missing="unknown_tokens")
    model = rates.find(breakdown.response_model, breakdown.requested_model)
    rate = None if model is None else _applied_rate(model, breakdown, prompt_tokens, rates)
    if rate is None:
        return Cost(missing="no_rate")

    counts = {
        "input": tokens.input_tokens,
        "cache_read": tokens.cache_read_tokens,
        "cache_write_5m": tokens.cache_write_5m_tokens,
        "cache_write_1h": tokens.cache_write_1h_tokens,
        "output": tokens.output_tokens,
    }
    amounts = [
        _amount(counts[category], rate.picousd_per_token.get(category)) for category in counts
    ]
    amounts.append(_amount(breakdown.web_search_requests, rate.picousd_per_web_search))
    if None in amounts:
        return Cost(missing="no_rate")
    total = sum(amounts)
    if total > LARGEST_STORABLE_COST:
        return Cost(missing="unknown_tokens")
    return Cost(picousd=total, rate=rate)


def as_usd(picousd: int) -> str:
    whole, fraction = divmod(picousd, PICOUSD_PER_USD)
    return f"{whole}.{fraction:012d}".rstrip("0").rstrip(".")


def _applied_rate(
    model: ModelRates, breakdown: Breakdown, prompt_tokens: int, rates: Rates
) -> AppliedRate | None:
    threshold = None
    prices: Mapping[str, int] | None = model.prices
    if breakdown.speed == "fast":
        prices = model.fast
    elif breakdown.speed not in (None, "standard"):
        prices = None
    else:
        for tier in model.tiers:
            if prompt_tokens > tier.above_prompt_tokens:
                threshold, prices = tier.above_prompt_tokens, tier.prices
    if prices is None:
        return None
    if breakdown.inference_geo == "us":
        prices = {
            category: round(price * US_INFERENCE_MULTIPLIER) for category, price in prices.items()
        }
    return AppliedRate(
        model=model.name,
        speed="fast" if breakdown.speed == "fast" else "standard",
        above_prompt_tokens=threshold,
        inference_geo=breakdown.inference_geo,
        picousd_per_token=dict(prices),
        picousd_per_web_search=rates.picousd_per_web_search,
    )


def _amount(count: int | None, price: int | None) -> int | None:
    if not count:
        return 0
    return None if price is None else count * price
