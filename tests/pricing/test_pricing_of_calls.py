import json
from contextlib import closing

import pytest

from llm_gateway.storage.database import MIGRATIONS
from tests.support.messages import TEXT, a_message, answers_streaming, answers_whole
from tests.support.previous_version import add_call, create_first_version

USAGE = {"input_tokens": 1000, "cache_read_input_tokens": 0, "output_tokens": 0}
NEW_MODEL = '\n[models."modelo-nuevo"]\ninput = 3\noutput = 6\n'


async def call(provider, gateway, agent, model, count, route="/v1/messages"):
    provider.respond = answers_whole(a_message(TEXT, model=model, usage=USAGE))
    async with agent.post(f"{gateway.url}/claude{route}", json={"model": model}) as response:
        await response.read()
    return (await gateway.wait_for_ended_calls(count))[-1]


async def test_a_streamed_call_is_saved_with_its_cost_and_the_applied_rate(provider, gateway, agent):
    usage = USAGE | {"speed": "fast", "inference_geo": "us"}
    provider.respond = answers_streaming(a_message(TEXT, model="claude-opus-5-6", usage=usage))
    async with agent.post(f"{gateway.url}/claude/v1/messages", json={}) as response:
        await response.read()
    (saved,) = await gateway.wait_for_ended_calls()
    cost = json.loads((await gateway.show(saved["id"])).stdout)["cost"]
    assert (cost["usd"], cost["missing"]) == ("0.0088", None)
    rate = cost["applied_rate"]
    assert (rate["model"], rate["speed"], rate["inference_geo"]) == ("claude-opus-5-6", "fast", "us")
    assert saved["cost_picousd"] == 1000 * rate["picousd_per_token"]["input"]


async def test_editing_the_rates_changes_only_the_calls_that_follow(provider, gateway, agent):
    before = await call(provider, gateway, agent, "claude-opus-5-6", 1)
    packaged = gateway.rates_file.read_text()
    opus = packaged.index('[models."claude-opus-5-6"]')
    gateway.rates_file.write_text(packaged[:opus] + packaged[opus:].replace("= 4", "= 5", 1))
    after = await call(provider, gateway, agent, "claude-opus-5-6", 2)
    assert (before["cost_picousd"], after["cost_picousd"]) == (4 * 10**9, 5 * 10**9)

    for count, broken in enumerate(("x = 1e99999999999999999999\n", "[models\n"), start=3):
        gateway.rates_file.write_text(broken)
        priced = await call(provider, gateway, agent, "claude-opus-5-6", count)
        assert priced["cost_picousd"] == 5 * 10**9
    assert "line 1" in (gateway.state / "gateway.log").read_text()
    result = await gateway.run("reprice")
    assert (result.returncode, "rates.toml" in result.stderr) == (1, True)

    await gateway.stop()
    await gateway.start()
    assert (await call(provider, gateway, agent, "claude-opus-5-6", 5))["cost_picousd"] == 4 * 10**9
    assert gateway.rates_file.read_text() == "[models\n"
    (first,) = gateway.query(f"SELECT * FROM calls WHERE id = '{before['id']}'")
    assert first["cost_picousd"] == 4 * 10**9


async def test_reprice_prices_only_the_calls_without_a_rate(provider, gateway, agent):
    known = await call(provider, gateway, agent, "claude-opus-5-6", 1)
    missing = await call(provider, gateway, agent, "modelo-nuevo", 2)
    await call(provider, gateway, agent, "modelo-raro", 3)
    counted = await call(provider, gateway, agent, "modelo-nuevo", 4, "/v1/messages/count_tokens")
    assert (missing["cost_picousd"], missing["cost_missing"]) == (None, "no_rate")
    assert (counted["cost_picousd"], counted["cost_missing"]) == (None, None)

    text = gateway.rates_file.read_text().replace("input = 4\n", "input = 9\n") + NEW_MODEL
    gateway.rates_file.write_text(text)
    first, second = await gateway.run("reprice"), await gateway.run("reprice")
    assert "precio nuevo: 1. Siguen sin tarifa: 1." in first.stdout
    assert "precio nuevo: 0. Siguen sin tarifa: 1." in second.stdout
    costs = {row["id"]: row["cost_picousd"] for row in gateway.query("SELECT * FROM calls")}
    assert (costs[known["id"]], costs[missing["id"]]) == (4 * 10**9, 3 * 10**9)


@pytest.mark.parametrize("version", [1, 2])
async def test_calls_of_previous_versions_get_a_cost(provider, gateway, version):
    await gateway.stop()
    for file in gateway.data.iterdir():
        file.unlink()
    message = a_message(TEXT, model="claude-opus-5-6", usage=USAGE | {"speed": "fast"})
    with closing(create_first_version(gateway.database_file)) as old:
        add_call(old, "a" * 40, {}, message)
        add_call(old, "b" * 40, {}, None, outcome="incomplete", interpreted=None)
        if version == 2:
            add_call(old, "c" * 40, {}, message)
            old.executescript(MIGRATIONS[1] + "PRAGMA user_version = 2;")
            old.executescript(
                "UPDATE calls SET breakdown_pending = 0;"
                f"UPDATE calls SET output_tokens = 0 WHERE id = '{'a' * 40}';"
            )
    await gateway.start()
    calls = await gateway.rows("SELECT * FROM calls WHERE breakdown_pending = 0 "
        " AND (cost_picousd IS NOT NULL OR cost_missing IS NOT NULL) ORDER BY id", 1 + version)
    assert [(row["cost_picousd"], row["cost_missing"]) for row in calls] == [
        (8 * 10**9, None),
        (None, "unknown_tokens"),
        (None, "unknown_tokens"),
    ][: 1 + version]
