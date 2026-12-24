import json
import sqlite3
from contextlib import closing

import pytest

from llm_gateway.storage.database import Database
from tests.support.gateway import Gateway
from tests.support.messages import READ, TEXT, THINKING, a_message, answers_streaming
from tests.support.previous_version import create_first_version
from tests.support.provider import answers, message_events, streams

TOOLS = [{"name": "Read", "description": "Lee un año"}, {"name": "Bash"}]
MESSAGES = [{"role": "user", "content": "¿qué hay?"}]
REQUEST = {
    "model": "opus",
    "max_tokens": 100,
    "system": "Eres un agente",
    "messages": MESSAGES,
    "tools": TOOLS,
}


async def send(gateway, agent, body=REQUEST):
    async with agent.post(f"{gateway.url}/claude/v1/messages", json=body) as response:
        await response.read()
    return (await gateway.wait_for_ended_calls())[0]["id"]


async def shown(gateway, *arguments):
    result = await gateway.show(*arguments)
    assert (result.returncode, result.stderr) == (0, "")
    return json.loads(result.stdout)


async def test_each_part_of_a_call_is_shown_apart(provider, gateway, agent):
    message = a_message(THINKING, TEXT, READ)
    provider.respond = answers_streaming(message)
    call_id = await send(gateway, agent)

    expected = {
        "system": "Eres un agente",
        "messages": MESSAGES,
        "tools": TOOLS,
        "response": message | {"content": [TEXT, READ]},
        "thinking": [{"text": "A ver...", "hidden": False}],
        "params": {"model": "opus", "max_tokens": 100},
    }
    for part, content in expected.items():
        assert await shown(gateway, call_id[:8], "--part", part) == content


async def test_without_a_part_it_shows_the_data_and_the_size_of_each_part(
    provider, gateway, agent
):
    provider.respond = answers_streaming(a_message(TEXT, READ))
    call_id = await send(gateway, agent)
    call = await shown(gateway, call_id[:4].upper())

    assert (call["id"], call["outcome"], call["breakdown"]) == (call_id, "ok", "completo")
    assert call["tokens"] == {
        "input_tokens": 12,
        "cache_read_tokens": 9000,
        "cache_write_5m_tokens": 300,
        "cache_write_1h_tokens": 100,
        "output_tokens": 450,
        "thinking_tokens": 200,
        "input_total": 9412,
    }
    assert call["tool_uses"] == [{"position": 0, "name": "Read", "id": "t1"}]
    tools_size = len(json.dumps(TOOLS, ensure_ascii=False, separators=(",", ":")).encode())
    assert call["part_bytes"]["tools"] == tools_size
    assert call["part_bytes"]["thinking"] is None


@pytest.mark.parametrize(
    "block",
    [
        {"type": "redacted_thinking", "data": "cifrado"},
        {"type": "thinking", "thinking": "", "signature": "cifrado"},
    ],
)
async def test_hidden_thinking_is_shown_as_existing(provider, gateway, agent, block):
    provider.respond = answers_streaming(a_message(block, TEXT))
    call_id = await send(gateway, agent)
    assert await shown(gateway, call_id, "--part", "thinking") == [{"text": None, "hidden": True}]


async def test_the_answer_of_a_failed_call_holds_the_error(provider, gateway, agent):
    error = {"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded"}}
    provider.respond = answers(529, json.dumps(error).encode())
    call_id = await send(gateway, agent)
    assert await shown(gateway, call_id, "--part", "response") == error


async def test_an_unknown_format_is_shown_without_breakdown(provider, gateway, agent):
    provider.respond = answers(200, b"<html>")
    call_id = await send(gateway, agent)
    call = await shown(gateway, call_id)
    assert call["breakdown"] == "sin desglosar"
    assert set(call["tokens"].values()) == {None}
    assert await shown(gateway, call_id, "--part", "response") == "<html>"


async def test_a_call_in_progress_can_be_shown(provider, gateway, agent):
    provider.respond = streams(*message_events("a")[:4], *[b": \n\n"] * 100, pause=0.05)
    async with agent.post(f"{gateway.url}/claude/v1/messages", json={}):
        (call,) = await gateway.rows("SELECT * FROM calls", 1)
        assert (await shown(gateway, call["id"]))["breakdown"] == "en curso"
        assert await shown(gateway, call["id"], "--part", "response") is None


async def test_text_that_is_not_valid_unicode_is_shown(gateway, agent):
    call_id = await send(gateway, agent, {"system": "a\ud800b"})
    assert await shown(gateway, call_id, "--part", "system") == "a\ud800b"


async def test_terminal_control_characters_are_shown_escaped(provider, gateway, agent):
    text = "a\x1b[31mb\u009b31mc\x7fd"
    provider.respond = streams(*message_events(text))
    call_id = await send(gateway, agent)
    result = await gateway.show(call_id, "--part", "response")
    assert json.loads(result.stdout)["content"][0]["text"] == text
    assert not {"\x1b", "\u009b", "\x7f"} & set(result.stdout)


async def test_an_unknown_prefix_is_reported(tmp_path, gateway, agent):
    await send(gateway, agent)
    for home in (gateway, Gateway(tmp_path / "sin_datos", "http://127.0.0.1:1")):
        for prefix in ("0" * 40, "zzzz", "\udcff" * 4):
            result = await home.show(prefix)
            assert (result.returncode, result.stdout) == (1, "")
            assert "No existe ninguna llamada que empiece por" in result.stderr
            assert "Traceback" not in result.stderr


async def test_an_ambiguous_prefix_lists_the_matches(tmp_path):
    gateway = Gateway(tmp_path, "http://127.0.0.1:1")
    ids = ["abcd1" + "0" * 35, "abcd2" + "0" * 35, "abce" + "0" * 36]
    gateway.data.mkdir(parents=True)
    Database(gateway.database_file).close()
    with closing(sqlite3.connect(gateway.database_file)) as connection:
        for call_id in ids:
            connection.execute(
                "INSERT INTO calls (id, agent, kind, method, path, started_at, outcome)"
                " VALUES (?, 'claude', 'inference', 'POST', '/v1/messages', 1, 'ok')",
                (call_id,),
            )
        connection.commit()
    result = await gateway.show("abcd")
    assert (result.returncode, result.stdout) == (1, "")
    assert [call_id in result.stderr for call_id in ids] == [True, True, False]


async def test_a_short_prefix_is_a_usage_error(gateway):
    result = await gateway.show("abc")
    assert result.returncode == 2
    assert "al menos 4 caracteres" in result.stderr


async def test_a_database_that_cannot_be_read_is_explained(tmp_path):
    gateway = Gateway(tmp_path, "http://127.0.0.1:1")
    create_first_version(gateway.database_file).close()
    result = await gateway.show("abcd")
    assert (result.returncode, "reinicia el gateway" in result.stderr) == (1, True)

    gateway.database_file.write_bytes(b"esto no es una base de datos" * 100)
    result = await gateway.show("abcd")
    assert (result.returncode, "No se pudo leer" in result.stderr) == (1, True)


@pytest.mark.parametrize("damage", ["UPDATE blobs SET data = x'00'", "DELETE FROM blobs"])
async def test_damaged_content_is_explained(gateway, agent, damage):
    call_id = await send(gateway, agent)
    with closing(sqlite3.connect(gateway.database_file)) as connection:
        connection.execute(damage)
        connection.commit()
    result = await gateway.show(call_id)
    assert (result.returncode, result.stdout) == (1, "")
    assert "El contenido guardado de la llamada está dañado" in result.stderr
    assert "Traceback" not in result.stderr
