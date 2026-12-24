import asyncio
import json
from collections import namedtuple
from contextlib import closing
from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest
from aiohttp.test_utils import TestClient, TestServer
from hypothesis import example, given, settings
from hypothesis import strategies as st

from llm_gateway.api.app import create_api
from llm_gateway.api.events import EventHub
from llm_gateway.api.reports import Billing, summary
from llm_gateway.api.token import ApiToken
from llm_gateway.recording.call import Call
from llm_gateway.storage.database import Database
from llm_gateway.storage.reading import ReadingDatabase
from tests.api.test_access import ROUTES

pytestmark = pytest.mark.property

SECRET = "s3cret-Token_de-prueba"
PICOUSD = 10**12
OUTCOMES = ("in_progress", "ok", "provider_error", "incomplete", "gateway_error")

Saved = namedtuple("Saved", "days_ago offset_ms agent model kind outcome cost")

calls = st.builds(
    Saved,
    days_ago=st.sampled_from([-1, 0, 1, 6, 7, 29, 30]) | st.integers(-1, 40),
    offset_ms=st.sampled_from([-1, 0, 1]) | st.integers(0, 82_800_000),
    agent=st.sampled_from(["claude", "codex", "pi"]),
    model=st.sampled_from([None, "a", "b"]),
    kind=st.sampled_from(["inference", "inference", "auxiliary"]),
    outcome=st.sampled_from(OUTCOMES),
    cost=st.none() | st.integers(0, 10**15),
)


def midnight(day: date) -> int:
    return int(datetime(day.year, day.month, day.day).timestamp() * 1000)


@settings(max_examples=400, deadline=None)
@given(saved=st.lists(calls, max_size=12), period=st.sampled_from(["today", "7d", "30d", "month"]))
def test_the_summary_is_exactly_the_sum_of_the_priced_calls_of_the_period(
    tmp_path_factory, saved, period
):
    today = date.today()
    file = tmp_path_factory.getbasetemp() / "summary.db"
    with closing(Database(file)) as database:
        database._connection.execute("DELETE FROM calls")
        for number, item in enumerate(saved):
            started_at = midnight(today - timedelta(days=item.days_ago)) + item.offset_ms
            call = Call(item.agent, item.kind, "POST", "/", [], started_at=started_at)
            database.save_started(call)
            database._connection.execute(
                "UPDATE calls SET outcome = ?, cost_picousd = ?, response_model = ? WHERE id = ?",
                (item.outcome, item.cost, item.model, call.id),
            )
    with closing(ReadingDatabase(file)) as reading:
        answer = summary(reading, Billing((), frozenset()), {"period": period})

    first = {
        "today": today,
        "7d": today - timedelta(days=6),
        "30d": today - timedelta(days=29),
        "month": today.replace(day=1),
    }[period]
    start, end = midnight(first), midnight(today + timedelta(days=1))
    counted = [
        item
        for item in saved
        if start <= midnight(today - timedelta(days=item.days_ago)) + item.offset_ms < end
        and item.kind == "inference"
        and item.outcome != "in_progress"
    ]

    def check(shown, items):
        priced = [item.cost for item in items if item.cost is not None]
        assert shown["call_count"] == len(items)
        assert shown["cost"]["unpriced_calls"] == len(items) - len(priced)
        assert shown["cost"]["partial"] == (len(priced) < len(items))
        if items and not priced:
            assert shown["cost"]["usd"] is None
        else:
            assert Decimal(shown["cost"]["usd"]) * PICOUSD == sum(priced)

    check(answer["total"], counted)
    assert {row["agent"] for row in answer["agents"]} == {item.agent for item in counted}
    for row in answer["agents"]:
        check(row, [item for item in counted if item.agent == row["agent"]])


almost = st.sampled_from(
    [SECRET[:-1], SECRET + "x", SECRET.swapcase(), SECRET[1:], "", f"{SECRET} {SECRET}"]
)
headers = st.one_of(
    st.text(st.characters(min_codepoint=32, max_codepoint=255, exclude_characters="\x7f")),
    st.builds("{} {}".format, st.sampled_from(["Bearer", "bearer", "Basic", ""]), almost),
    st.sampled_from([SECRET, f"Basic {SECRET}", f"Bearer{SECRET}", f"Token Bearer {SECRET}"]),
)
paths = st.sampled_from(ROUTES) | st.text("abc/.%2f?&=", max_size=20).map(lambda text: f"/x{text}")


def test_no_request_gets_data_without_the_exact_token(tmp_path):
    file = tmp_path / "gateway.db"
    with closing(Database(file)):
        pass

    async def start() -> TestClient:
        api = create_api(file, ApiToken(SECRET), Billing((), frozenset()), EventHub())
        client = TestClient(TestServer(api))
        await client.start_server()
        return client

    async def ask(method: str, path: str, authorization: str | None) -> tuple[int, str]:
        given = {} if authorization is None else {"Authorization": authorization}
        async with client.request(method, path, headers=given) as response:
            return response.status, await response.text()

    with asyncio.Runner() as runner:
        client = runner.run(start())

        @settings(max_examples=500, deadline=None)
        @given(
            method=st.sampled_from(["GET", "POST", "HEAD", "OPTIONS", "PUT"]),
            path=paths,
            authorization=st.none() | headers,
        )
        @example(method="GET", path="/summary", authorization=None)
        def refused(method, path, authorization):
            status, body = runner.run(ask(method, path, authorization))
            assert status == 401
            assert method == "HEAD" or set(json.loads(body)) == {"error"}

        try:
            refused()
            assert runner.run(ask("GET", "/summary", f"Bearer {SECRET}"))[0] == 200
        finally:
            runner.run(client.close())
