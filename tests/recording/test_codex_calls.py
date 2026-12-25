import asyncio
import json
import zlib
from compression import zstd

import pytest

from tests.support.codex import (
    REAL_REQUESTS,
    SESSION,
    answering,
    completed,
    connection,
    converse,
    create,
    created,
    delta,
    real_answers,
    started_message,
    usage_of,
    websocket,
)
from tests.support.provider import streams

TOKENS = (
    "input_tokens",
    "cache_read_tokens",
    "cache_write_5m_tokens",
    "output_tokens",
    "thinking_tokens",
)


def tokens(call):
    return tuple(call[name] for name in TOKENS)


async def shown(gateway, call_id, *arguments):
    result = await gateway.show(call_id, *arguments)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


async def test_a_real_conversation_becomes_one_turn_with_its_calls(gateway, provider, agent):
    answers = real_answers()
    provider.respond = answering(*answers)
    async with connection(agent, gateway) as socket:
        received = await converse(socket, *REAL_REQUESTS)
        assert received == [message for answer in answers for message in answer]
        warm_up, first, second = await gateway.wait_for_ended_calls(3)

    assert [call["kind"] for call in (warm_up, first, second)] == [
        "auxiliary",
        "inference",
        "inference",
    ]
    assert tokens(first) == (3765, 9600, 0, 62, 0)
    assert tokens(second) == (93, 13362, 0, 16, 0)
    assert {call["outcome"] for call in (first, second)} == {"ok"}
    for call in (first, second):
        assert call["first_byte_ms"] <= call["first_token_ms"] <= call["duration_ms"]

    [session] = await gateway.rows("SELECT * FROM sessions", 1)
    assert session["project"] == "/home/user/project"
    [turn] = await gateway.rows("SELECT * FROM turns", 1)
    assert turn["user_text"].startswith("Lee nota.txt")
    assert first["turn_id"] == second["turn_id"] == turn["id"]

    detail = await shown(gateway, second["id"])
    assert detail["context"] == {
        "previous_call_id": first["id"],
        "inherited_messages": 4,
        "complete": True,
    }
    messages = await shown(gateway, second["id"], "--part", "messages")
    assert [item["type"] for item in messages] == [
        "message",
        "message",
        "message",
        "custom_tool_call",
        "custom_tool_call_output",
    ]
    tools = await shown(gateway, second["id"], "--part", "tools")
    assert [tool["name"] for tool in tools] == ["exec", "agents.spawn"]
    assert len(await shown(gateway, second["id"], "--part", "system")) == 4


@pytest.mark.parametrize("compress", [zstd.compress, zlib.compress], ids=["zstd", "deflate"])
async def test_the_http_mode_is_recorded_the_same_way(gateway, provider, agent, compress):
    usage = usage_of(10_000, 500, read=8000, written=300, reasoning=200)
    events = [created("r1"), started_message(), delta("Hola"), completed("r1", "Hola", usage=usage)]
    stream = b"".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n".encode() for e in events)
    provider.respond = streams(stream, headers={"Content-Type": "application/octet-stream"})
    encoding = "zstd" if compress is zstd.compress else "deflate"
    body = compress(json.dumps(create("cuenta")).encode())
    async with agent.post(
        f"{gateway.url}/codex/responses",
        data=body,
        headers={"Content-Encoding": encoding, "session-id": SESSION, "thread-id": SESSION},
    ) as response:
        assert await response.read() == stream
    assert provider.received[0].body == body
    [call] = await gateway.wait_for_ended_calls()
    assert (call["kind"], call["outcome"], call["interpreted"]) == ("inference", "ok", 1)
    assert tokens(call) == (1700, 8000, 300, 500, 200)


async def test_simultaneous_responses_are_told_apart(gateway, provider, agent):
    async def interleave(socket):
        await socket.receive()
        await socket.receive()
        for message in (
            created("ra", stream_id="a"),
            created("rb", stream_id="b"),
            {"type": "response.nuevo", "raro": [1]},
            {"sin": "tipo", "stream_id": "b"},
            started_message(stream_id="b"),
            delta("de b", stream_id="b"),
            completed("rb", "de b", usage=usage_of(20, 2), stream_id="b"),
            {"type": "response.metadata", "response_id": "rb", "stream_id": "b"},
            started_message(stream_id="a"),
            delta("de a", stream_id="a"),
        ):
            await socket.send_json(message)
        await socket.send_str("[")
        await asyncio.sleep(0.1)
        await socket.close(code=1011)

    provider.respond = websocket(interleave)
    async with connection(agent, gateway) as socket:
        await socket.send_json(create("para a", stream_id="a"))
        await socket.send_json(create("para b", stream_id="b"))
        async for _ in socket:
            pass
    calls = await gateway.wait_for_ended_calls(2)
    by_text = {gateway.body(c["id"], "request")["input"][0]["content"][0]["text"]: c for c in calls}
    cut, finished = by_text["para a"], by_text["para b"]
    assert (finished["outcome"], finished["input_tokens"]) == ("ok", 20)
    assert (cut["outcome"], cut["input_tokens"]) == ("incomplete", None)
    [message] = gateway.body(cut["id"], "response")["output"]
    assert message["content"][0]["text"] == "de a"


async def test_a_key_split_between_two_messages_is_not_stored(gateway, provider, agent):
    key = "sk-proj-" + "a1B2" * 12
    provider.respond = answering(
        [created("r1"), started_message(), delta(key[:20]), delta(key[20:]), completed("r1", key)],
        [created("r2"), started_message(), delta(key[:20]), delta(key[20:])],
    )
    async with connection(agent, gateway, Authorization=f"Bearer {key}") as socket:
        await converse(socket, create("Hola"))
        await socket.send_json(create("Otra"))
        for _ in range(4):
            await asyncio.wait_for(socket.receive(), 5)
    calls = await gateway.wait_for_ended_calls(2)
    for call in calls:
        assert "[REDACTED]" in json.dumps(gateway.body(call["id"], "response"))
    await gateway.stop()
    assert b"a1B2a1B2a1B2" not in gateway.everything_written()


async def test_a_failure_and_a_lost_previous_call_are_visible(gateway, provider, agent):
    error = {
        "type": "error",
        "status": 400,
        "error": {"code": "previous_response_not_found", "message": "No existe"},
    }
    provider.respond = answering([error], [created("r2"), completed("r2", "Hola")])
    async with connection(agent, gateway) as socket:
        lost = create(previous_response_id="perdida")
        await converse(socket, lost, lost)
        failed, continued = await gateway.wait_for_ended_calls(2)
    assert (failed["outcome"], failed["status"]) == ("provider_error", 400)
    detail = await shown(gateway, continued["id"])
    assert detail["context"] == {
        "previous_call_id": None,
        "inherited_messages": 0,
        "complete": False,
    }
