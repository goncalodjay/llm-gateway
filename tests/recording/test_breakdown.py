import asyncio
import gzip

import pytest
from aiohttp import web

from tests.support.messages import (
    BASH,
    READ,
    TEXT,
    THINKING,
    USAGE,
    a_message,
    answers_streaming,
    answers_whole,
)
from tests.support.provider import answers, event, message_events, streams

TOKENS = (
    "input_tokens",
    "cache_read_tokens",
    "cache_write_5m_tokens",
    "cache_write_1h_tokens",
    "output_tokens",
    "thinking_tokens",
)
UNKNOWN = (None,) * 6


async def recorded(gateway, agent, route="/v1/messages"):
    async with agent.post(f"{gateway.url}/claude{route}", json={"model": "opus"}) as response:
        await response.read()
    (call,) = await gateway.wait_for_ended_calls()
    return call


def tokens(call):
    return tuple(call[name] for name in TOKENS)


def tool_uses(gateway):
    return gateway.query("SELECT position, name, tool_use_id FROM tool_uses ORDER BY position")


@pytest.mark.parametrize("answer", [answers_streaming, answers_whole])
async def test_tokens_models_and_tools_are_the_same_with_and_without_stream(
    provider, gateway, agent, answer
):
    message = a_message(THINKING, TEXT, READ, BASH)
    provider.respond = answer(message)
    call = await recorded(gateway, agent)

    assert tokens(call) == (12, 9000, 300, 100, 450, 200)
    assert call["web_search_requests"] == 3
    assert (call["requested_model"], call["response_model"]) == ("opus", "claude-opus-5-6-20260901")
    assert (call["stop_reason"], call["interpreted"]) == ("tool_use", 1)
    assert tool_uses(gateway) == [
        {"position": 0, "name": "Read", "tool_use_id": "t1"},
        {"position": 1, "name": "Bash", "tool_use_id": "t2"},
    ]
    assert gateway.body(call["id"], "response") == message
    assert (call["first_token_ms"] is None) == (answer is answers_whole)


@pytest.mark.parametrize("answer", [answers_streaming, answers_whole])
@pytest.mark.parametrize(
    ("usage", "expected"),
    [
        (None, UNKNOWN),
        ({"input_tokens": 0, "output_tokens": 0}, (0, None, None, None, 0, None)),
        ({"cache_creation_input_tokens": 400}, (None, None, 400, None, None, None)),
        (USAGE | {"cache_creation": None}, (12, 9000, 400, None, 450, 200)),
        ({"input_tokens": "12", "output_tokens": -1, "cache_read_input_tokens": True}, UNKNOWN),
        ({"input_tokens": 2**70, "output_tokens": 5}, (None, None, None, None, 5, None)),
    ],
)
async def test_a_count_that_was_not_reported_is_unknown(
    provider, gateway, agent, answer, usage, expected
):
    provider.respond = answer(a_message(TEXT, usage=usage))
    call = await recorded(gateway, agent)
    assert tokens(call) == expected
    assert call["interpreted"] == 1


async def test_first_byte_and_first_token_are_measured_apart(provider, gateway, agent):
    start, block, ping, text, *rest = message_events("Hola")

    async def respond(request):
        response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await asyncio.sleep(0.1)
        await response.prepare(request)
        await response.write(start + block + ping)
        await asyncio.sleep(0.3)
        await response.write(text)
        await asyncio.sleep(0.3)
        await response.write(b"".join(rest))
        return response

    provider.respond = respond
    call = await recorded(gateway, agent)
    assert 90 <= call["first_byte_ms"] < 250
    assert 390 <= call["first_token_ms"] < 600
    assert call["duration_ms"] >= 690


async def test_the_first_token_of_a_compressed_answer_is_measured(provider, gateway, agent):
    start, block, ping, text, *rest = message_events("Hola")
    chunks = [gzip.compress(start + block + ping), gzip.compress(text), gzip.compress(b"".join(rest))]
    provider.respond = streams(*chunks, pause=0.2, headers={"Content-Encoding": "gzip"})
    call = await recorded(gateway, agent)
    assert 190 <= call["first_token_ms"] < 390


async def test_an_interrupted_call_keeps_the_tokens_that_arrived(provider, gateway, agent):
    provider.respond = streams(*message_events("Ho")[:4])
    call = await recorded(gateway, agent)
    assert (call["outcome"], call["interpreted"]) == ("incomplete", 1)
    assert tokens(call) == (12, None, None, None, None, None)


@pytest.mark.parametrize(
    "answer",
    [
        answers(529, b'{"type":"error","error":{"type":"overloaded_error"}}'),
        streams(*message_events("Ho")[:4], event("error", error={"type": "overloaded_error"})),
    ],
)
async def test_a_provider_error_has_unknown_tokens(provider, gateway, agent, answer):
    provider.respond = answer
    call = await recorded(gateway, agent)
    assert (call["outcome"], call["interpreted"]) == ("provider_error", 1)
    assert tokens(call) == UNKNOWN
    assert call["requested_model"] == "opus"


async def test_names_that_cannot_be_stored_do_not_lose_the_call(provider, gateway, agent):
    provider.respond = answers(
        200, b'{"model": "\\ud800", "content": [{"type": "tool_use", "name": "a\\ud800"}, 3]}'
    )
    call = await recorded(gateway, agent)
    assert (call["interpreted"], call["response_model"]) == (1, "?")
    assert tool_uses(gateway) == [{"position": 0, "name": "a?", "tool_use_id": None}]


async def test_only_the_last_output_counts_of_a_stream_are_saved(provider, gateway, agent):
    provisional = {"output_tokens": 1, "output_tokens_details": {"thinking_tokens": 0}}
    provider.respond = streams(
        event("message_start", message=a_message(usage=provisional)),
        event("message_delta", delta={}, usage={"output_tokens": 15}),
        event("message_delta", delta={"stop_reason": "end_turn"}, usage={"output_tokens": 40}),
        event("message_stop"),
    )
    call = await recorded(gateway, agent)
    assert (call["output_tokens"], call["thinking_tokens"]) == (40, None)


NESTED = '{"a":' + "[" * 3000 + "]" * 3000 + "}"


@pytest.mark.parametrize(
    "malformed",
    [
        b'data: {"choices": [], "usage": {"input_tokens": 3}}\n\n',
        event("content_block_start", index=1, content_block=READ | {"input": {}})
        + event(
            "content_block_delta",
            index=1,
            delta={"type": "input_json_delta", "partial_json": NESTED},
        ),
        event("content_block_start", index=0, content_block=[]),
        event("content_block_delta", index=0, delta={"type": [], "text": "Hola"}),
    ],
)
async def test_a_malformed_stream_is_saved_without_breakdown(provider, gateway, agent, malformed):
    start, block, *_, stop = message_events()
    provider.respond = streams(start, block, malformed, stop)
    call = await recorded(gateway, agent)
    assert (call["interpreted"], tokens(call)) == (0, UNKNOWN)
    assert malformed.decode() in gateway.body(call["id"], "response")
    assert gateway.query("SELECT * FROM recording_gaps") == []
