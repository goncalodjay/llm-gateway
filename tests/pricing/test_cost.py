import pytest

from llm_gateway.formats.breakdown import Breakdown, Tokens
from llm_gateway.pricing.cost import as_usd, cost_of
from llm_gateway.pricing.rates import InvalidRates, parse_rates
from llm_gateway.pricing.rates_file import RatesFile


@pytest.fixture
def rates(tmp_path):
    return RatesFile(tmp_path / "no-existe.toml").current()


def usage(model, input=0, read=None, write_5m=None, write_1h=None, output=0, **changes):
    tokens = Tokens(input, read, write_5m, write_1h, output)
    return Breakdown(True, response_model=model, tokens=tokens, **changes)


@pytest.mark.parametrize(
    ("used", "usd"),
    [
        (usage("claude-opus-5-6", 1000, 10_000, 2000, 0, 500), "0.026"),
        (usage("claude-opus-5-6", 0, 0, 0, 1000, 0), "0.008"),
        (usage("claude-haiku-5-5", 50_000, 50_000, output=1000), "0.006"),
        (usage("claude-haiku-5-5", 50_001, 50_000, output=1000), "0.0300005"),
        (usage("claude-opus-5-6", 1000, 10_000, 0, 0, 500, speed="fast"), "0.032"),
        (usage("claude-opus-5-6", 1000, 10_000, 0, 0, 500, inference_geo="us"), "0.0176"),
        (usage("claude-opus-5-6", 0, output=1, web_search_requests=3), "0.03002"),
        (usage("claude-haiku-4-5-20251001", 1000), "0.001"),
        (usage("interno", 1000, requested_model="claude-haiku-4-5"), "0.001"),
        (usage("beam-contributor", 1000, output=1000), "0"),
        (usage("gpt-6-sol", 1000, 271_000, output=1000, speed="fast"), "0.1324"),
        (usage("gpt-6-sol", 1000, 272_000, output=1000, speed="fast"), "0.2556"),
    ],
)
def test_a_call_costs_the_public_rate_of_its_model(rates, used, usd):
    cost = cost_of(used, rates)
    assert as_usd(cost.picousd) == usd


@pytest.mark.parametrize(
    ("used", "reason"),
    [
        (usage("modelo-nuevo", 1000), "no_rate"),
        (usage("claude-haiku-4-5", 1000, speed="fast"), "no_rate"),
        (usage("claude-opus-5-6", 1000, speed="ultrafast"), "no_rate"),
        (usage("glm-5.4", 1000, write_5m=1), "no_rate"),
        (usage("claude-opus-5-6", None), "unknown_tokens"),
        (usage("claude-opus-5-6", 1000, output=None), "unknown_tokens"),
        (usage("claude-opus-5-6", 2**62), "unknown_tokens"),
        (Breakdown(recognized=True, response_model="modelo-nuevo"), "unknown_tokens"),
    ],
)
def test_a_cost_that_cannot_be_known_is_never_zero(rates, used, reason):
    cost = cost_of(used, rates)
    assert (cost.picousd, cost.missing, cost.rate) == (None, reason, None)
    assert cost_of(usage("glm-5.4", 1000, write_5m=0), rates).picousd == 1_400_000_000


@pytest.mark.parametrize(
    "table",
    [
        "input = 1\noutput = 1",
        "input = 0\noutput = 1\n[models.m.fast]\ninput = 2\noutput = 2",
        "input = 1\noutput = 0\n[models.m.fast]\ninput = 2\noutput = 2",
    ],
    ids=["no-fast-rate", "free-input", "free-output"],
)
def test_a_fast_call_above_a_tier_without_a_known_proportion_has_no_price(table):
    tier = "[[models.m.tiers]]\nabove_prompt_tokens = 100\ninput = 4\noutput = 4"
    rates = parse_rates(f"[models.m]\n{table}\n{tier}")
    cost = cost_of(usage("m", 101, output=1, speed="fast"), rates)
    assert (cost.picousd, cost.missing) == (None, "no_rate")


@pytest.mark.parametrize(
    ("text", "complaint"),
    [
        ("[models.m]\ninput = 1\noutput = = 2", "line 3"),
        ("[models.m]\ninput = -1\noutput = 2", "models.m.input no puede ser negativo"),
        ("[models.m]\ninput = 1", "falta models.m.output"),
        ("[models.m]\ninput = 1\noutput = 2\nouptut = 3", "models.m.ouptut"),
        ("[models.m]\ninput = nan\noutput = 2", "models.m.input"),
        ("[models.m]\ninput = 1e999999\noutput = 2", "models.m.input"),
        ("[models.m]\ninput = 0.0000001\noutput = 2", "demasiados decimales"),
        ("[models.m]\ninput = 1e-9999999\noutput = 2", "demasiados decimales"),
        ("[models.m]\ninput = 1.0000000000000000000000000000001\noutput = 2", "demasiados decimales"),
        ("[models.m]\ninput = 1e99999999999999999999\noutput = 2", "número fuera de rango: 1e9999"),
        ("[tools]\nweb_search_per_1000 = 'diez'", "tools.web_search_per_1000"),
    ],
)
def test_invalid_rates_name_what_is_wrong(text, complaint):
    with pytest.raises(InvalidRates, match=complaint):
        parse_rates(text)
