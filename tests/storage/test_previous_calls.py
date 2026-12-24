from contextlib import closing

import pytest

from llm_gateway.recording.interpret import break_down_saved
from llm_gateway.storage.database import Database
from tests.support.gateway import Gateway
from tests.support.messages import BASH, READ, TEXT, USAGE, a_message
from tests.support.previous_version import add_call, create_first_version

REQUEST = {"model": "opus", "messages": [{"role": "user", "content": "hola"}]}
DONE = "SELECT * FROM calls WHERE breakdown_pending = 0 ORDER BY id"


@pytest.fixture
async def gateway(tmp_path, provider):
    gateway = Gateway(tmp_path, provider.url)
    yield gateway
    await gateway.stop()


async def test_the_calls_of_the_previous_version_are_broken_down(gateway):
    with closing(create_first_version(gateway.database_file)) as old:
        for number in range(50):
            message = a_message(TEXT, READ, BASH, usage=USAGE | {"input_tokens": number})
            add_call(old, f"{number:040x}", REQUEST, message)
    await gateway.start()

    calls = await gateway.rows(DONE, 50)
    assert [call["input_tokens"] for call in calls] == list(range(50))
    assert {(call["output_tokens"], call["requested_model"]) for call in calls} == {(450, "opus")}
    assert {call["first_token_ms"] for call in calls} == {None}
    assert len(gateway.query("SELECT * FROM tool_uses")) == 100


async def test_an_interrupted_breakdown_continues_without_repeating_rows(gateway):
    with closing(create_first_version(gateway.database_file)) as old:
        for number in range(30):
            add_call(old, f"{number:040x}", REQUEST, a_message(READ, BASH))
    with closing(Database(gateway.database_file)) as database:
        for call_id, was_interpreted in database.calls_without_breakdown(12):
            breakdown = break_down_saved(
                database.read_body(call_id, "request"),
                database.read_body(call_id, "response"),
                was_interpreted=was_interpreted,
            )
            database.save_breakdown(call_id, breakdown)
            database.save_breakdown(call_id, breakdown)
    assert len(gateway.query(DONE)) == 12

    await gateway.start()
    await gateway.rows(DONE, 30)
    assert len(gateway.query("SELECT * FROM tool_uses")) == 60


async def test_incomplete_unreadable_and_damaged_previous_calls(gateway):
    unfinished = a_message(TEXT, stop_reason=None, usage={"input_tokens": 12, "output_tokens": 1})
    with closing(create_first_version(gateway.database_file)) as old:
        add_call(old, "a" * 40, REQUEST, unfinished, outcome="incomplete")
        add_call(old, "b" * 40, REQUEST, "<html>", interpreted=0)
        add_call(old, "c" * 40, REQUEST, None, outcome="incomplete", interpreted=None)
        add_call(old, "d" * 40, REQUEST, a_message(TEXT | {"text": "roto"}))
        old.execute(
            "UPDATE blobs SET data = x'00' WHERE hash IN"
            f" (SELECT hash FROM body_blobs WHERE call_id = '{'d' * 40}' AND side = 'response')"
        )
        old.commit()
    await gateway.start()

    calls = await gateway.rows(DONE, 4)
    assert [
        (call["id"][0], call["interpreted"], call["input_tokens"], call["output_tokens"])
        for call in calls
    ] == [("a", 1, 12, None), ("b", 0, None, None), ("c", None, None, None), ("d", 0, None, None)]
    assert calls[1]["requested_model"] == "opus"


async def test_new_calls_are_recorded_while_previous_ones_are_pending(gateway, agent):
    with closing(create_first_version(gateway.database_file)) as old:
        for number in range(300):
            add_call(old, f"{number:040x}", REQUEST, a_message(READ))
    await gateway.start()
    async with agent.post(f"{gateway.url}/claude/v1/messages", json=REQUEST) as response:
        assert response.status == 200
        await response.read()
    (call,) = await gateway.rows("SELECT * FROM calls WHERE response_model = 'claude-opus-5-6'", 1)
    assert call["output_tokens"] == 15
    await gateway.rows(DONE, 301)
