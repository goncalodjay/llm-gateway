import asyncio
import json
import time

import pytest

from llm_gateway.api.events import MOST_WAITING_EVENTS, EventHub
from llm_gateway.recording.call import Call
from tests.support.api import USD, Api, noon, opened, save_call
from tests.support.conversation import TOOLS, Talk, answer_as_asked, used_tool, user
from tests.support.messages import READ, a_message, answers_whole


async def test_pages_neither_repeat_nor_skip_while_sessions_arrive(stopped, api):
    with opened(stopped) as database:
        for number in range(5):
            save_call(database, noon(1) + number // 2, USD, session=f"s{number}")
        expected = {row["id"] for row in stopped.query("SELECT id FROM sessions")}
        await stopped.start()
        seen, cursor = [], {}
        while cursor is not None:
            page = await api.get("/sessions", limit="2", agent="claude", **cursor)
            seen += [session["id"] for session in page["sessions"]]
            assert all(session["cost"]["usd"] == "1" for session in page["sessions"])
            save_call(database, noon(0) + len(seen), USD, session=f"nueva {len(seen)}")
            cursor = page["next_cursor"] and {"cursor": page["next_cursor"]}
    assert (len(seen), set(seen)) == (5, expected)


async def test_from_a_session_down_to_the_content_of_a_call(provider, gateway, agent):
    provider.respond = answers_whole(a_message(READ, READ | {"id": "t9"}))
    messages = [user("mira a.py"), *used_tool(1)]
    talk = Talk(gateway, agent)
    await talk.call(messages, session="s")
    await talk.sessions()
    api = Api(gateway, agent)

    (listed,) = (await api.get("/sessions"))["sessions"]
    session = await api.get(f"/sessions/{listed['id'][:8].upper()}")
    (turn,) = session["turns"]
    assert (listed["turn_count"], turn["user_text"], turn["call_count"]) == (1, "mira a.py", 1)
    assert turn["tools"] == [{"name": "Read", "count": 2}]
    (call,) = (await api.get(f"/turns/{turn['id']}"))["calls"]
    detail = await api.get(f"/calls/{call['id']}")
    assert (detail["breakdown"], detail["cost"]["usd"]) == ("complete", call["cost"]["usd"])
    assert detail["cost"]["applied_rate"]["model"] == "claude-opus-5-6"
    part = await api.get(f"/calls/{call['id']}/parts/messages")
    assert part == {"id": call["id"], "part": "messages", "content": messages}
    assert (await api.get(f"/calls/{call['id']}/parts/tools"))["content"] == TOOLS
    assert (await api.get(f"/calls/{call['id']}/parts/thinking"))["content"] is None


async def test_a_session_is_served_by_pages_with_its_calls_in_progress(stopped, api):
    await stopped.start()
    with opened(stopped) as database:
        for number in range(5):
            save_call(database, noon(1) + number, USD, session="a")
        save_call(database, noon(1), USD, session="b")
        running = {}
        for name in "ab":
            headers = [("X-Claude-Code-Session-Id", name), ("x-claude-code-agent-id", "explora")]
            call = Call("claude", "inference", "POST", "/v1/messages", headers)
            database.save_started(call)
            running[name] = call.id
    sessions = {
        row["reported_id"]: row["id"] for row in stopped.query("SELECT id, reported_id FROM sessions")
    }

    seen = []
    for after in (0, 2, 4, 6):
        page = await api.get(f"/sessions/{sessions['a']}", after=str(after), limit="2")
        assert (page["turn_count"], page["cost"]["usd"]) == (5, "5")
        ((call_id, subagent),) = [(call["id"], call["subagent_id"]) for call in page["in_progress"]]
        assert (call_id, subagent) == (running["a"], "explora")
        seen += [turn["order"] for turn in page["turns"]]
    assert seen == [1, 2, 3, 4, 5]
    whole = await api.get(f"/sessions/{sessions['a']}")
    assert [turn["order"] for turn in whole["turns"]] == seen
    assert (await api.answer(f"/sessions/{sessions['a']}", after="-1"))[0] == 400

    third = whole["turns"][2]["id"]
    ((found,), _) = (await api.get("/search", q=third)).values()
    assert (found["type"], found["session_id"], found["order"]) == ("turn", sessions["a"], 3)


async def test_a_call_is_announced_at_once_and_can_already_be_read(provider, gateway, agent):
    provider.respond = answer_as_asked
    api = Api(gateway, agent)
    async with agent.get(f"{gateway.url}/api/v1/events", headers=api.headers) as stream:
        await Talk(gateway, agent).call([user("hola")], session="s")
        answered = time.monotonic()
        async with asyncio.timeout(5):
            started, finished = [await _next_event(stream) for _ in range(2)]
        assert time.monotonic() - answered < 1
        assert (started[0], finished[0]) == ("call.started", "call.finished")
        assert started[1] == finished[1]
        async with asyncio.timeout(5):
            while (call := await api.get(f"/calls/{finished[1]['call_id']}"))["session_id"] is None:
                assert (await _next_event(stream))[0] == "call.finished"
        assert call["outcome"] == "ok"
        stopping = time.monotonic()
        assert await gateway.stop() == 0
        assert time.monotonic() - stopping < 3


async def _next_event(stream) -> tuple[str, dict[str, str]]:
    lines = (await stream.content.readuntil(b"\n\n")).decode().splitlines()
    return lines[0].removeprefix("event: "), json.loads(lines[1].removeprefix("data: "))


async def test_a_client_that_does_not_read_is_disconnected():
    hub = EventHub()
    cut = asyncio.Event()
    with hub.client(cut.set), hub.client(pytest.fail) as reading:
        for number in range(MOST_WAITING_EVENTS + 1):
            assert not cut.is_set()
            hub.publish("call.started", str(number))
            assert str(number).encode() in await reading.get()
        assert cut.is_set()
