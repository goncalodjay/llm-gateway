import json
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st

from llm_gateway.pricing.cost import Cost
from llm_gateway.recording.call import Call, UnredactedExchange
from llm_gateway.recording.interpret import break_down_saved, complete_call
from llm_gateway.storage.database import Database
from tests.support.messages import BASH, READ, TEXT, THINKING, a_message
from tests.support.provider import event

pytestmark = pytest.mark.property

counts = st.integers(0, 2**63 - 1)
not_a_count = st.none() | st.booleans() | st.integers(max_value=-1) | st.text(max_size=3)
reported = counts | not_a_count


def some_of(**fields):
    return st.fixed_dictionaries({}, optional=fields)


usages = st.none() | some_of(
    input_tokens=reported,
    cache_read_input_tokens=reported,
    cache_creation_input_tokens=reported,
    cache_creation=st.none()
    | some_of(ephemeral_5m_input_tokens=reported, ephemeral_1h_input_tokens=reported),
    output_tokens=reported,
    output_tokens_details=st.none() | some_of(thinking_tokens=reported),
    server_tool_use=st.none() | some_of(web_search_requests=reported),
)
blocks = st.lists(st.sampled_from([TEXT, THINKING, READ, BASH]), max_size=5)


def complete(response: bytes, content_type: str):
    call = Call("claude", "inference", "POST", "/v1/messages", [])
    headers = [("Content-Type", content_type)]
    exchange = UnredactedExchange(call, [], b'{"model":"opus"}', headers, response, "complete")
    return call, complete_call(exchange).bodies


def streamed(start_usage, final_usage) -> bytes:
    return b"".join(
        [
            event("message_start", message=a_message(usage=start_usage, stop_reason=None)),
            event("message_delta", delta={"stop_reason": "end_turn"}, usage=final_usage),
            event("message_stop"),
        ]
    )


def count(usage, *path):
    for name in path:
        usage = usage.get(name) if isinstance(usage, dict) else None
    return usage if type(usage) is int and usage >= 0 else None


@settings(max_examples=2000, deadline=None)
@given(usages)
@example({"cache_creation_input_tokens": 400})
def test_a_count_is_saved_only_as_the_provider_reported_it(usage):
    written_5m = count(usage, "cache_creation", "ephemeral_5m_input_tokens")
    written_1h = count(usage, "cache_creation", "ephemeral_1h_input_tokens")
    if written_5m is None and written_1h is None:
        written_5m = count(usage, "cache_creation_input_tokens")
    expected = (
        count(usage, "input_tokens"),
        count(usage, "cache_read_input_tokens"),
        written_5m,
        written_1h,
        count(usage, "output_tokens"),
        count(usage, "output_tokens_details", "thinking_tokens"),
        count(usage, "server_tool_use", "web_search_requests"),
    )
    whole = json.dumps(a_message(TEXT, usage=usage)).encode()
    call, _ = complete(whole, "application/json")
    tokens = call.breakdown.tokens
    assert call.interpreted
    assert (
        tokens.input_tokens,
        tokens.cache_read_tokens,
        tokens.cache_write_5m_tokens,
        tokens.cache_write_1h_tokens,
        tokens.output_tokens,
        tokens.thinking_tokens,
        call.breakdown.web_search_requests,
    ) == expected


@settings(max_examples=2000, deadline=None)
@given(start=usages, final=usages)
@example({"output_tokens": 1, "output_tokens_details": {"thinking_tokens": 0}}, {"output_tokens": 9})
def test_the_output_counts_of_a_stream_come_only_from_its_final_usage(start, final):
    call, _ = complete(streamed(start, final), "text/event-stream")
    tokens = call.breakdown.tokens
    assert call.interpreted
    assert tokens.output_tokens == count(final, "output_tokens")
    assert tokens.thinking_tokens == count(final, "output_tokens_details", "thinking_tokens")


@settings(max_examples=150, deadline=None)
@given(usage=usages, content=blocks, repetitions=st.integers(1, 3))
def test_breaking_down_a_call_again_leaves_the_same_data(usage, content, repetitions):
    call, bodies = complete(
        json.dumps(a_message(*content, usage=usage)).encode(), "application/json"
    )
    with TemporaryDirectory() as directory:
        with closing(Database(Path(directory) / "gateway.db")) as database:
            call.cost = Cost(missing="no_rate")
            database.save_started(call)
            database.save_finished(call, bodies)

            def saved():
                return database.find("calls", call.id), database.read_tool_uses(call.id)

            once = saved()
            for _ in range(repetitions):
                again = break_down_saved(
                    database.read_body(call.id, "request"),
                    database.read_body(call.id, "response"),
                    was_interpreted=True,
                    output_known=None,
                )
                database.save_breakdown(call.id, again, Cost(missing="no_rate"))
                assert saved() == once
            assert [tool["name"] for tool in once[1]] == [
                block["name"] for block in content if block["type"] == "tool_use"
            ]
