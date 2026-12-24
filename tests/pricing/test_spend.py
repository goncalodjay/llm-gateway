from contextlib import closing
from decimal import Decimal

from llm_gateway.config import load_config
from llm_gateway.formats.breakdown import Breakdown
from llm_gateway.pricing.cost import Cost, as_usd
from llm_gateway.pricing.spend import Month, real_spend
from llm_gateway.recording.call import Call
from llm_gateway.storage.database import Database

SETTINGS = """
[[subscriptions]]
name = "Claude Max"
agents = ["claude"]
amount = "100.00"
currency = "EUR"
since = "2026-01-31"
until = "2026-12-01"

[[subscriptions]]
name = "OpenCode Go"
agents = ["opencode", "hermes", "pi"]
amount = "10"
currency = "USD"
since = "2026-06-01"

[agents.codex]
billing = "api"
"""


def a_call(agent, started_at, cost):
    call = Call(agent, "inference", "POST", "/v1/messages", [], started_at=started_at, outcome="ok")
    call.breakdown, call.cost = Breakdown(recognized=True), cost
    return call


def test_the_month_adds_its_whole_fees_and_the_metered_calls_apart_from_the_rest(tmp_path):
    file = tmp_path / "config.toml"
    file.write_text(SETTINGS)
    config = load_config(file)
    december = Month(2026, 12)
    start, end = december.milliseconds()

    def spent(month, costs):
        return real_spend(month, config.subscriptions, config.metered_agents, costs)

    with closing(Database(tmp_path / "gateway.db")) as database:
        for call in (
            a_call("codex", start - 1, Cost(picousd=10**12)),
            a_call("codex", start, Cost(picousd=300_000)),
            a_call("codex", end - 1, Cost(missing="no_rate")),
            a_call("codex", end, Cost(picousd=10**12)),
            a_call("claude", start, Cost(picousd=40 * 10**12)),
        ):
            database.save_started(call)
        costs = database.cost_by_agent(start, end)

    spend = spent(december, costs)
    assert [(item.name, item.agents) for item in spend.subscriptions] == [
        ("Claude Max", ("claude",)),
        ("OpenCode Go", ("opencode", "hermes", "pi")),
    ]
    assert spend.totals == {"EUR": Decimal("100.00"), "USD": Decimal("10.0000003")}
    assert set(spend.metered) == {"codex"}
    assert spend.metered["codex"].unpriced_calls == 1
    assert spent(Month(2026, 1), {}).totals == {"EUR": Decimal("100.00")}
    assert spent(Month(2027, 1), {}).totals == {"USD": Decimal("10")}
    file.write_text("")
    config = load_config(file)
    assert not spent(december, costs).configured


def test_a_million_tiny_costs_add_up_exactly(tmp_path):
    with closing(Database(tmp_path / "gateway.db")) as database:
        database._connection.execute(
            "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < 1000000)"
            " INSERT INTO calls (id, agent, kind, method, path, started_at, outcome, cost_picousd)"
            " SELECT printf('%040x', i), 'codex', 'inference', 'POST', '/', 1, 'ok', 300000 FROM n"
        )
        assert as_usd(database.cost_by_agent(0, 2)["codex"].picousd) == "0.3"
