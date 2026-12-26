import json
from fractions import Fraction

import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st

from llm_gateway.formats.breakdown import Breakdown, Tokens
from llm_gateway.pricing.cost import cost_of
from llm_gateway.pricing.rates import parse_rates

pytestmark = pytest.mark.property

CATEGORIES = ("input", "cache_read", "cache_write_5m", "cache_write_1h", "output")
CACHE = CATEGORIES[1:4]

counts = st.sampled_from([0, 1, 99_999, 100_000, 100_001]) | st.integers(0, 10**7)
prices = st.sampled_from(["0", "0.01", "0.125", "4"]) | st.decimals(0, 200, places=6).map(
    lambda price: f"{price:f}"
)
price_tables = st.fixed_dictionaries(
    {"input": prices, "output": prices}, optional={name: prices for name in CACHE}
)
fast_tables = st.fixed_dictionaries({"input": prices, "output": prices})
usages = st.fixed_dictionaries(
    {
        "input": counts | st.none(),
        "output": counts | st.none(),
        **{name: counts | st.none() for name in CACHE},
    }
)


def lines(header, table):
    return [header, *(f"{name} = {price}" for name, price in table.items())]


def rates_text(normal, tier, fast, search):
    text = [] if search is None else lines("[tools]", {"web_search_per_1000": search})
    text += lines("[models.m]", normal)
    if tier is not None:
        text += lines("[[models.m.tiers]]", {"above_prompt_tokens": 100_000} | tier)
    if fast is not None:
        text += lines("[models.m.fast]", fast)
    return "\n".join(text)


def expected_prices(normal, tier, fast, usage, speed, geo):
    table = normal
    is_long = tier is not None and sum(usage[name] or 0 for name in CATEGORIES[:4]) > 100_000
    if speed == "fast" and is_long:
        if fast is None or not Fraction(normal["input"]) or not Fraction(normal["output"]):
            return None
        table = {
            name: Fraction(price) * Fraction(fast[base]) / Fraction(normal[base])
            for name, price in tier.items()
            for base in ["output" if name == "output" else "input"]
        }
    elif speed == "fast":
        if fast is None:
            return None
        table = dict(fast)
        for name in CACHE:
            if name in normal and Fraction(normal["input"]):
                proportion = Fraction(fast["input"]) / Fraction(normal["input"])
                table[name] = Fraction(round(Fraction(normal[name]) * proportion * 10**6), 10**6)
    elif is_long:
        table = tier
    multiplier = Fraction(11, 10) if geo == "us" else 1
    return {name: round(Fraction(price) * 10**6 * multiplier) for name, price in table.items()}


@settings(max_examples=3000, deadline=None)
@given(
    normal=price_tables,
    tier=st.none() | price_tables,
    fast=st.none() | fast_tables,
    search=st.none() | prices,
    usage=usages,
    searches=st.none() | st.integers(0, 50),
    speed=st.sampled_from([None, "standard", "fast"]),
    geo=st.sampled_from([None, "global", "us"]),
    model=st.sampled_from(["m", "m-20260101", "otro"]),
)
@example(
    normal={"input": "1", "output": "1"},
    tier={"input": "2", "output": "2"},
    fast=None,
    search=None,
    usage={"input": 50_001, "cache_read": 50_000, "output": 1}
    | {"cache_write_5m": None, "cache_write_1h": 0},
    searches=None,
    speed=None,
    geo=None,
    model="m",
)
def test_a_cost_is_the_exact_sum_of_its_categories_or_unknown_but_never_a_false_zero(
    normal, tier, fast, search, usage, searches, speed, geo, model
):
    tokens = Tokens(*(usage[name] for name in CATEGORIES))
    call = Breakdown(
        True,
        response_model=model,
        tokens=tokens,
        web_search_requests=searches,
        speed=speed,
        inference_geo=geo,
    )
    cost = cost_of(call, parse_rates(rates_text(normal, tier, fast, search)))

    table = expected_prices(normal, tier, fast, usage, speed, geo)
    used = {name for name in CATEGORIES if usage[name]}
    if usage["input"] is None or usage["output"] is None:
        missing = "unknown_tokens"
    elif model == "otro" or table is None or used - set(table) or (searches and search is None):
        missing = "no_rate"
    else:
        missing = None
    assert cost.missing == missing
    if missing is not None:
        assert (cost.picousd, cost.rate_data) == (None, None)
        return

    saved = json.loads(json.dumps(cost.rate_data))
    assert saved["picousd_per_token"] == table
    prompt = sum(usage[name] or 0 for name in CATEGORIES[:4])
    tiered = tier is not None and prompt > 100_000
    assert saved["above_prompt_tokens"] == (100_000 if tiered else None)
    assert (saved["model"], saved["inference_geo"]) == ("m", geo)
    assert saved["speed"] == (speed or "standard")
    of_searches = (searches or 0) * (saved["picousd_per_web_search"] or 0)
    assert of_searches == (searches or 0) * Fraction(search or 0) * 10**9
    assert cost.picousd == of_searches + sum(
        usage[name] * saved["picousd_per_token"][name] for name in used
    )
