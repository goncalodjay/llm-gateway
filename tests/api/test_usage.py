import time
from datetime import date

import pytest

from llm_gateway.local_days import day_limits_ms
from tests.support.api import USD, noon, opened, save_call

BILLING = """
[[subscriptions]]
name = "Claude Max"
agents = ["claude"]
amount = "100.00"
currency = "EUR"
since = "2020-01-01"
"""


async def test_the_summary_adds_exactly_the_priced_calls_of_each_period(stopped, api):
    stopped.config_file.write_text(stopped.config_file.read_text() + BILLING)
    with opened(stopped) as database:
        save_call(database, noon(0), 26 * USD // 1000)
        save_call(database, noon(10), USD // 2)
        save_call(database, noon(3), None, agent="codex", outcome="provider_error")
        save_call(database, noon(3), 1, agent="hermes")
        save_call(database, noon(0), 7 * USD, kind="auxiliary")
    await stopped.start()
    await api.get("/summary")
    with opened(stopped) as database:
        save_call(database, noon(0), None, outcome="in_progress")

    today, week, month = [
        await api.get("/summary", period=period) for period in ("today", "7d", "30d")
    ]
    assert today["total"]["cost"] == {"usd": "0.026", "partial": False, "unpriced_calls": 0}
    assert week["total"]["cost"]["usd"] == "0.026000000001"
    assert month["total"]["cost"] == {
        "usd": "0.526000000001",
        "partial": True,
        "unpriced_calls": 1,
    }
    assert (month["total"]["call_count"], month["total"]["errors"]) == (4, 1)
    assert month["total"]["tokens"]["input_tokens"] == 40
    assert [(item["agent"], item["cost"]["usd"]) for item in month["agents"]] == [
        ("claude", "0.526"),
        ("hermes", "0.000000000001"),
        ("codex", None),
    ]
    assert month["real_spend"]["totals"] == [{"currency": "EUR", "amount": "100.00"}]
    assert month["real_spend"]["metered"] == []


async def test_an_agent_shows_each_day_its_models_and_its_usual_latency(stopped, api):
    with opened(stopped) as database:
        for seconds, model in ((1, "a"), (30, "b"), (2, "b")):
            save_call(database, noon(1), USD, duration=seconds * 1000, model=model, session="s")
        save_call(database, noon(1), USD, outcome="incomplete", duration=90_000, model="b")
        for number in range(21):
            save_call(database, noon(20) + number, agent="codex", session=f"s{number}")
    await stopped.start()

    claude = await api.get("/agents/claude")
    assert [day["cost"]["usd"] for day in claude["days"]] == ["0"] * 5 + ["4", "0"]
    assert claude["days"][-1]["date"] == date.today().isoformat()
    assert (claude["median_duration_ms"], claude["median_first_token_ms"]) == (2000, 200)
    assert [(item["model"], item["cost"]["usd"]) for item in claude["models"]] == [
        ("b", "3"),
        ("a", "1"),
    ]
    codex = await api.get("/agents/codex", period="today")
    assert (codex["total"]["call_count"], codex["median_duration_ms"]) == (0, None)
    assert len(codex["sessions"]) == 20


async def test_an_empty_database_gives_zeros_and_empty_lists(stopped, api):
    await stopped.start()
    summary = await api.get("/summary")
    assert summary["total"]["cost"] == {"usd": "0", "partial": False, "unpriced_calls": 0}
    assert set(summary["total"]["tokens"].values()) == {0, False}
    assert (summary["agents"], summary["recording_gaps"]) == ([], 0)
    assert summary["real_spend"]["configured"] is False
    assert await api.get("/sessions") == {"sessions": [], "next_cursor": None}
    assert await api.get("/search", q="hola") == {"results": [], "next_cursor": None}


@pytest.mark.parametrize(
    ("day", "hours"),
    [(date(2026, 3, 29), 23), (date(2026, 10, 25), 25), (date(2026, 12, 24), 24)],
)
def test_a_day_lasts_what_the_local_clock_says(monkeypatch, day, hours):
    with monkeypatch.context() as changed:
        changed.setenv("TZ", "Europe/Madrid")
        time.tzset()
        start, end = day_limits_ms(day)
    time.tzset()
    assert end - start == hours * 3_600_000
