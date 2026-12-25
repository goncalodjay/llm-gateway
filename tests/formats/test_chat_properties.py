import json

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from llm_gateway.recording.call import Arrival, Call, UnredactedExchange
from llm_gateway.recording.content import rebuild
from llm_gateway.recording.interpret import complete_call
from tests.support.chat import USAGE, call_piece, chunk, delta, end

pytestmark = pytest.mark.property

never_a_secret = st.characters(exclude_categories=["Cs", "Lu"], exclude_characters="@")
texts = st.text(never_a_secret, min_size=1, max_size=20)
answers = st.fixed_dictionaries(
    {}, optional={"content": texts, "reasoning_content": texts, "refusal": texts}
)
tools = st.lists(
    st.tuples(st.text("abc_", min_size=1, max_size=5), st.dictionaries(texts, texts, max_size=2)),
    max_size=3,
)


def split(draw, text):
    cuts = sorted(draw(st.lists(st.integers(0, len(text)), max_size=4)))
    return [text[start:stop] for start, stop in zip([0, *cuts], [*cuts, len(text)])]


def interleaved(draw, queues):
    while queues := [queue for queue in queues if queue]:
        yield draw(st.sampled_from(queues)).pop(0)


@st.composite
def streamed_answers(draw):
    expected, queues = [], []
    for index in range(draw(st.integers(1, 3))):
        message, called = draw(answers), draw(tools)
        expected.append((message, called))
        for field, text in message.items():
            queues.append([delta(index, **{field: piece}) for piece in split(draw, text)])
        for number, (name, arguments) in enumerate(called):
            first, *others = split(draw, json.dumps(arguments))
            opening = call_piece(number, first, id=f"{index}-{number}", type="function", name=name)
            pieces = [opening, *(call_piece(number, piece) for piece in others)]
            queues.append([delta(index, tool_calls=[piece]) for piece in pieces])
    content = list(interleaved(draw, queues))
    endings = [end("stop", index) for index in range(len(expected))]
    has_endings, has_done = draw(st.booleans()), draw(st.booleans())
    events = [*map(chunk, content), *(map(chunk, endings) if has_endings else [])]
    events += [chunk(usage=USAGE), *([b"data: [DONE]\n\n"] if has_done else [])]
    if draw(st.booleans()):
        events = [sent.replace(b"\n", b"\r\n") for sent in events]
    return expected, content, events, has_endings, has_done


def read_back(message):
    called = message.pop("tool_calls", [])
    functions = [call["function"] for call in called]
    return message, [(each["name"], json.loads(each["arguments"])) for each in functions]


@settings(max_examples=1000, deadline=None)
@given(streamed_answers(), st.lists(st.floats(0, 1), max_size=8))
def test_a_chat_answer_is_the_same_however_its_stream_is_split(streamed, cuts):
    expected, content, events, has_endings, has_done = streamed
    finished = has_endings or has_done
    stream = b"".join(events)
    limits = sorted({*(max(1, int(cut * len(stream))) for cut in cuts), len(stream)})
    call = Call("hermes", "inference", "POST", "/chat/completions", [])
    headers = [("Content-Type", "text/event-stream")]
    arrivals = [Arrival(number, limit) for number, limit in enumerate(limits)]
    exchange = UnredactedExchange(call, [], b"{}", headers, stream, "complete", arrivals)
    saved = complete_call(exchange).bodies["response"]

    if not content and not has_endings:
        assert (call.interpreted, call.breakdown.tokens.input_tokens) == (False, None)
        return
    assert (call.interpreted, call.outcome) == (True, "ok" if finished else "incomplete")
    tokens = call.breakdown.tokens
    assert (tokens.input_tokens, tokens.cache_read_tokens) == (400, 600)
    assert tokens.output_tokens == (50 if finished else None)
    assert [(tool.name, tool.id) for tool in call.breakdown.tool_uses] == [
        (name, f"{index}-{number}")
        for index, (_, called) in enumerate(expected)
        for number, (name, _) in enumerate(called)
    ]
    answer = rebuild(saved.shape, saved.layout, saved.blobs.__getitem__)
    choices = {choice["index"]: choice for choice in answer["choices"]}
    for index, wanted in enumerate(expected):
        choice = choices.pop(index, {"message": {}, "finish_reason": None})
        assert read_back(choice["message"]) == wanted
        assert choice["finish_reason"] == ("stop" if has_endings else None)
    assert not choices

    first = next(
        (
            sum(map(len, events[: position + 1])) - events[position].endswith(b"\r\n")
            for position, choice in enumerate(content)
            if any(choice["delta"].values())
        ),
        None,
    )
    arrived = [number for number, limit in enumerate(limits) if first and limit >= first]
    assert call.first_token_ms == (arrived[0] if arrived else None)
