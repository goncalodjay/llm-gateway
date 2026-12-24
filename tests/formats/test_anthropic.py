from llm_gateway.formats.anthropic import assemble_stream
from tests.support.provider import event, message_events


def stream(*events: bytes) -> str:
    return b"".join(events).decode()


def block(index: int, content_block: dict, *deltas: dict) -> list[bytes]:
    return [
        event("content_block_start", index=index, content_block=content_block),
        *(event("content_block_delta", index=index, delta=delta) for delta in deltas),
        event("content_block_stop", index=index),
    ]


def test_thinking_text_and_tools_are_rebuilt():
    start, *_, delta, stop = message_events()
    assembled = assemble_stream(
        stream(
            start,
            *block(
                0,
                {"type": "thinking", "thinking": "", "signature": ""},
                {"type": "thinking_delta", "thinking": "A ver"},
                {"type": "thinking_delta", "thinking": "..."},
                {"type": "signature_delta", "signature": "firma"},
            ),
            *block(
                1,
                {"type": "text", "text": ""},
                {"type": "text_delta", "text": "Miro"},
                {"type": "citations_delta", "citation": {"n": 1}},
                {"type": "citations_delta", "citation": {"n": 2}},
            ),
            *block(
                2,
                {"type": "tool_use", "id": "t1", "name": "Read", "input": {}},
                {"type": "input_json_delta", "partial_json": '{"file": "a'},
                {"type": "input_json_delta", "partial_json": '.py"}'},
            ),
            *block(3, {"type": "tool_use", "id": "t2", "name": "Ls", "input": {}}),
            event("evento_futuro", dato=1),
            delta,
            stop,
        )
    )
    assert assembled.finished and not assembled.failed
    assert assembled.message["content"] == [
        {"type": "thinking", "thinking": "A ver...", "signature": "firma"},
        {"type": "text", "text": "Miro", "citations": [{"n": 1}, {"n": 2}]},
        {"type": "tool_use", "id": "t1", "name": "Read", "input": {"file": "a.py"}},
        {"type": "tool_use", "id": "t2", "name": "Ls", "input": {}},
    ]
    assert assembled.message["stop_reason"] == "end_turn"


def test_usage_counts_replace_the_previous_ones():
    start, *_, stop = message_events()
    updates = [
        event("message_delta", delta={}, usage={"output_tokens": 15, "input_tokens": None}),
        event("message_delta", delta={}, usage={"output_tokens": 40}),
    ]
    assembled = assemble_stream(stream(start, *updates, stop))
    assert assembled.message["usage"] == {"input_tokens": 12, "output_tokens": 40}


def test_a_stream_cut_inside_a_tool_and_an_event_keeps_what_arrived():
    start, *_ = message_events()
    tool = block(
        0,
        {"type": "tool_use", "id": "t1", "name": "Read", "input": {}},
        {"type": "input_json_delta", "partial_json": '{"file": "a'},
    )[:2]
    assembled = assemble_stream(stream(start, *tool, b'data: {"type": "content_bl'))
    assert not assembled.finished
    assert assembled.message["content"][0]["partial_input"] == '{"file": "a'
