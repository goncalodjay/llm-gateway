from collections.abc import Mapping
from dataclasses import asdict, dataclass
from fractions import Fraction
from typing import Any, Literal

from llm_gateway.formats.breakdown import Breakdown
from llm_gateway.pricing.rates import PICOUSD_PER_USD, ModelRates, Prices, Rates

US_INFERENCE_MULTIPLIER = Fraction(11, 10)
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
    prices: Mapping[str, int | Fraction] | None = model.prices
    for tier in model.tiers:
        if prompt_tokens > tier.above_prompt_tokens:
            threshold, prices = tier.above_prompt_tokens, tier.prices
    if breakdown.speed == "fast":
        prices = model.fast if threshold is None else _tier_at_fast_ratio(prices, model)
    elif breakdown.speed not in (None, "standard"):
        prices = None
    if prices is None:
        return None
    multiplier = US_INFERENCE_MULTIPLIER if breakdown.inference_geo == "us" else 1
    return AppliedRate(
        model=model.name,
        speed="fast" if breakdown.speed == "fast" else "standard",
        above_prompt_tokens=threshold,
        inference_geo=breakdown.inference_geo,
        picousd_per_token={
            category: round(price * multiplier) for category, price in prices.items()
        },
        picousd_per_web_search=rates.picousd_per_web_search,
    )


def _tier_at_fast_ratio(prices: Prices, model: ModelRates) -> dict[str, Fraction] | None:
    if model.fast is None or 0 in (model.prices["input"], model.prices["output"]):
        return None
    ratios = {
        name: Fraction(model.fast[name], model.prices[name]) for name in ("input", "output")
    }
    return {
        category: price * ratios["output" if category == "output" else "input"]
        for category, price in prices.items()
    }


def _amount(count: int | None, price: int | None) -> int | None:
    if not count:
        return 0
    return None if price is None else count * price
