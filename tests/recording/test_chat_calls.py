import json

import pytest

from tests.support.chat import (
    TOOLS,
    USAGE,
    call_piece,
    chat_answer,
    chunk,
    data,
    delta,
    end,
    used_tool,
    user,
)
from tests.support.messages import TEXT, a_message
from tests.support.provider import answers, streams

ROUTE = "/chat/completions"
QUESTION = {
    "model": "glm-5.4",
    "stream": True,
    "messages": [
        {"role": "system", "content": "Eres un agente"},
        user("¿De qué color es?"),
        *used_tool(1),
    ],
    "tools": TOOLS,
}


async def recorded(gateway, agent, name="hermes", route=ROUTE, body=QUESTION, count=1):
    async with agent.post(f"{gateway.url}/{name}{route}", json=body) as response:
        await response.read()
    return (await gateway.wait_for_ended_calls(count))[-1]


async def shown(gateway, call, *arguments):
    result = await gateway.show(call["id"], *arguments)
    assert (result.returncode, result.stderr) == (0, "")
    return json.loads(result.stdout)


async def test_a_chat_stream_keeps_its_text_tools_tokens_and_cost(gateway, provider, agent):
    provider.respond = streams(
        chunk(delta(role="assistant")),
        chunk(delta(reasoning_content="Leo ")),
        chunk(delta(reasoning_content="las dos")),
        *(chunk(delta(content=text)) for text in ("Voy ", "a ", "leer")),
        chunk(delta(tool_calls=[call_piece(0, "", id="a", type="function", name="read_file")])),
        chunk(delta(tool_calls=[call_piece(1, '{"pa', id="b", type="function", name="grep")])),
        chunk(delta(tool_calls=[call_piece(0, '{"path": "nota.txt"}')])),
        chunk(delta(tool_calls=[call_piece(1, 'th": ')])),
        chunk(end("tool_calls")),
        chunk(usage=USAGE),
        b"data: [DONE]\n\n",
    )
    call = await recorded(gateway, agent)

    detail = await shown(gateway, call)
    assert (detail["breakdown"], detail["outcome"]) == ("completo", "ok")
    assert detail["stop_reason"] == "tool_calls"
    tokens = detail["tokens"]
    assert (tokens["input_tokens"], tokens["cache_read_tokens"]) == (400, 600)
    assert (tokens["output_tokens"], tokens["thinking_tokens"]) == (50, 20)
    assert detail["cost"]["usd"] == "0.000936"
    assert [(tool["name"], tool["id"]) for tool in detail["tool_uses"]] == [
        ("read_file", "a"),
        ("grep", "b"),
    ]
    answer = (await shown(gateway, call, "--part", "response"))["content"]
    assert [block.get("text", block.get("input")) for block in answer] == [
        "Voy a leer",
        {"path": "nota.txt"},
        '{"path": ',
    ]
    assert await shown(gateway, call, "--part", "thinking") == [
        {"text": "Leo las dos", "hidden": False}
    ]
    assert await shown(gateway, call, "--part", "system") == [
        {"type": "text", "text": "Eres un agente"}
    ]
    messages = await shown(gateway, call, "--part", "messages")
    assert [block["type"] for message in messages for block in message["content"]] == [
        "text",
        "tool_use",
        "tool_result",
    ]


async def test_an_unusual_chat_stream_never_invents_data(gateway, provider, agent):
    provider.respond = streams(chunk(delta(content="Hola")), chunk(end()), b"data: [DONE]\n\n")
    without_usage = await recorded(gateway, agent)
    assert (without_usage["interpreted"], without_usage["outcome"]) == (1, "ok")
    assert (without_usage["input_tokens"], without_usage["output_tokens"]) == (None, None)
    assert without_usage["cost_missing"] == "unknown_tokens"
    assert json.loads(provider.received[-1].body) == QUESTION

    provider.respond = streams(
        chunk(delta(content="uno"), delta(1, content="dos"), usage={"prompt_tokens": 1}),
        chunk(end(), end(index=1)),
        *chat_answer(model="sin-tarifa")[-2:],
    )
    unpriced = QUESTION | {"model": "sin-tarifa"}
    repeated = await recorded(gateway, agent, body=unpriced, count=2)
    assert (repeated["input_tokens"], repeated["output_tokens"]) == (400, 50)
    assert (repeated["response_model"], repeated["cost_missing"]) == ("sin-tarifa", "no_rate")
    choices = gateway.body(repeated["id"], "response")["choices"]
    assert [choice["message"]["content"] for choice in choices] == ["uno", "dos"]

    provider.respond = streams(
        chunk(delta(content="Ho")), data({"error": {"message": "sin capacidad"}})
    )
    failed = await recorded(gateway, agent, count=3)
    assert (failed["outcome"], failed["output_tokens"]) == ("provider_error", None)
    assert gateway.body(failed["id"], "response")["error"] == {"message": "sin capacidad"}


@pytest.mark.parametrize(
    ("route", "arrives_at"),
    [
        ("/v1/messages?beta=true", "/v1/messages?beta=true"),
        ("/messages", "/v1/messages"),
        ("/v1/v1/messages", "/v1/messages"),
    ],
)
async def test_the_route_decides_the_protocol_and_the_version_is_never_repeated(
    gateway, provider, agent, route, arrives_at
):
    provider.respond = answers(body=json.dumps(a_message(TEXT)).encode())
    call = await recorded(gateway, agent, "pi", route, {"messages": [user("Hola")]})
    assert provider.received[-1].path == arrives_at
    assert (call["kind"], call["interpreted"], call["stop_reason"]) == ("inference", 1, "tool_use")


async def test_an_unknown_protocol_is_forwarded_and_saved_without_breakdown(
    gateway, provider, agent
):
    answer = b'data: {"candidates": [{"content": {"parts": [{"text": "Hola"}]}}]}\r\n\r\n'
    provider.respond = streams(answer)
    route = "/models/gemini-4-argon:streamGenerateContent?alt=sse"
    call = await recorded(gateway, agent, "opencode", route, {"contents": []})
    assert provider.received[-1].path == f"/v1{route}"
    detail = await shown(gateway, call)
    assert (detail["kind"], detail["breakdown"], detail["outcome"]) == (
        "inference",
        "sin desglosar",
        "ok",
    )
    assert "Hola" in gateway.body(call["id"], "response")
