import json

import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st

from llm_gateway.recording.call import Call, UnredactedExchange
from llm_gateway.recording.content import rebuild
from llm_gateway.recording.interpret import complete_call
from llm_gateway.recording.secrets import redact_json
from tests.support.provider import event, message_events

pytestmark = pytest.mark.property

ALPHANUMERIC = "abcXYZ0123456789"
texts = st.text(st.characters(), max_size=400)
values = st.recursive(
    st.none() | st.booleans() | st.integers() | st.floats(allow_nan=False) | texts,
    lambda inner: st.lists(inner, max_size=4) | st.dictionaries(texts, inner, max_size=4),
    max_leaves=15,
)
bodies = values | st.dictionaries(
    st.sampled_from(["system", "messages", "tools", "model", "metadata"]) | texts, values
)


def a_secret(prefix: str, size: int):
    return st.text(ALPHANUMERIC, min_size=size, max_size=size + 30).map(prefix.__add__)


secrets = st.one_of(
    a_secret("sk-ant-api03-", 40),
    a_secret("sk-", 40),
    a_secret("ghp_", 36),
    a_secret("gho_", 36),
    a_secret("ghs_", 36),
    a_secret("github_pat_", 40),
    a_secret("glpat-", 20),
    a_secret("xoxb-", 20),
    st.text("ABC234", min_size=16, max_size=16).map("AKIA".__add__),
    st.text("ABC234", min_size=16, max_size=16).map("ASIA".__add__),
    st.text(ALPHANUMERIC, min_size=35, max_size=35).map("AIza".__add__),
    st.text(ALPHANUMERIC, min_size=20, max_size=60).map(lambda s: f"eyJ{s}.eyJ{s}.{s}"),
    st.text(ALPHANUMERIC, min_size=64, max_size=200).map(
        lambda s: f"-----BEGIN PRIVATE KEY-----\n{s}\n-----END PRIVATE KEY-----"
    ),
)
contexts = st.sampled_from(["{}", "clave: {} fin", "x\n{}\ny", 'k="{}"', "A=1\n\t{}", "({})", "ñ {}"])


def complete(request: bytes, response: bytes, content_type: str):
    call = Call("claude", "inference", "POST", "/v1/messages", [])
    headers = [("Content-Type", content_type)]
    exchange = UnredactedExchange(call, [], request, headers, response, "complete")
    return call, complete_call(exchange).bodies


@settings(max_examples=1000, deadline=None)
@given(bodies)
@example({"messages": ["\ud800"], "otro": "\ud800" * 300})
def test_a_saved_json_body_is_rebuilt_equal_to_the_original_with_its_secrets_hidden(body):
    call, saved = complete(json.dumps(body).encode(), b"", "application/json")
    stored = saved["request"]
    rebuilt = rebuild(stored.shape, json.loads(json.dumps(stored.layout)), stored.blobs.__getitem__)
    assert call.interpreted
    assert json.dumps(rebuilt) == json.dumps(redact_json(body))


@settings(max_examples=1000, deadline=None)
@given(
    secret=secrets,
    context=contexts,
    escapes=st.integers(0, 2),
    kind=st.sampled_from(["text", "thinking", "tool"]),
    cuts=st.lists(st.floats(0, 1), max_size=12),
)
@example("sk-ant-api03-" + "a1" * 20, "x\n{}\ny", 1, "tool", [0.5])
def test_a_secret_is_never_saved_however_the_stream_is_split(secret, context, escapes, kind, cuts):
    text = context.replace("{}", secret)
    for _ in range(escapes):
        text = json.dumps(text)
    sent = json.dumps({"content": text}) if kind == "tool" else text
    limits = [0, *sorted(int(cut * len(sent)) for cut in cuts), len(sent)]
    pieces = [sent[start:end] for start, end in zip(limits, limits[1:])]

    block, delta, field = {
        "text": ({"type": "text", "text": ""}, "text_delta", "text"),
        "thinking": ({"type": "thinking", "thinking": ""}, "thinking_delta", "thinking"),
        "tool": ({"type": "tool_use", "input": {}}, "input_json_delta", "partial_json"),
    }[kind]
    start, *_, stop = message_events()
    stream = [
        start,
        event("content_block_start", index=0, content_block=block),
        *(
            event("content_block_delta", index=0, delta={"type": delta, field: piece})
            for piece in pieces
        ),
        stop,
    ]

    call, saved = complete(b"{}", b"".join(stream), "text/event-stream")
    stored = saved["response"]
    written = json.dumps(stored.layout).encode() + b"".join(stored.blobs.values())
    assert call.interpreted
    assert b"[REDACTED]" in written
    for line in secret.split("\n"):
        if "PRIVATE KEY" not in line:
            assert line.encode() not in written
