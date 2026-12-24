import asyncio
import json
import sqlite3
import stat
import time

import pytest

from llm_gateway.recording.call import Call, UnredactedExchange
from llm_gateway.recording.recorder import Recorder
from tests.support.gateway import Gateway
from tests.support.provider import answers, event, message_events, streams

MESSAGES = "/claude/v1/messages"
API_KEY = "sk-ant-api03-" + "A1b2C3d4" * 8


async def send(agent, gateway, body, **options):
    options.setdefault("json", body)
    async with agent.post(gateway.url + MESSAGES, **options) as response:
        await response.read()
        return response.status


async def test_a_call_is_saved_with_its_content_and_times(provider, gateway, agent):
    request = {"model": "claude-opus-5-6", "messages": [{"role": "user", "content": "hola"}]}
    await send(agent, gateway, request)

    (call,) = await gateway.wait_for_ended_calls()
    assert (call["agent"], call["kind"], call["method"], call["path"]) == (
        "claude",
        "inference",
        "POST",
        "/v1/messages",
    )
    assert (call["outcome"], call["status"], call["interpreted"]) == ("ok", 200, 1)
    assert len(call["id"]) == 40
    assert 0 <= call["first_byte_ms"] <= call["duration_ms"]
    assert gateway.body(call["id"], "request") == request
    response = gateway.body(call["id"], "response")
    assert response["content"] == [{"type": "text", "text": "Hola"}]
    assert response["usage"] == {"input_tokens": 12, "output_tokens": 15}


async def test_a_key_in_the_prompt_reaches_the_provider_but_is_never_saved(
    provider, gateway, agent
):
    prompt = f"mi clave es {API_KEY}"
    await send(agent, gateway, {"messages": [{"role": "user", "content": prompt}]})

    assert API_KEY.encode() in provider.received[0].body
    (call,) = await gateway.wait_for_ended_calls()
    saved = gateway.body(call["id"], "request")
    assert saved["messages"][0]["content"] == "mi clave es [REDACTED]"
    assert API_KEY.encode() not in gateway.everything_written()


async def test_a_key_split_between_two_events_is_hidden(provider, gateway, agent):
    provider.respond = streams(*message_events(f"usa {API_KEY[:25]}", f"{API_KEY[25:]} y ya"))
    await send(agent, gateway, {})
    (call,) = await gateway.wait_for_ended_calls()
    saved = gateway.body(call["id"], "response")
    assert saved["content"][0]["text"] == "usa [REDACTED] y ya"


async def test_credentials_in_headers_and_address_are_never_saved(provider, gateway, agent):
    provider.respond = answers(200, b"{}", {"Set-Cookie": "sesion=galleta-privada"})
    async with agent.post(
        gateway.url + MESSAGES + "?api_key=clave-en-la-url",
        json={},
        headers={"Authorization": "Bearer abc123secreto", "X-Api-Key": "otra-clave", "x-app": "cli"},
    ) as response:
        assert "galleta-privada" in response.headers["Set-Cookie"]

    assert provider.received[0].headers["authorization"] == "Bearer abc123secreto"
    (call,) = await gateway.wait_for_ended_calls()
    assert ["x-app", "cli"] in json.loads(call["request_headers"])
    written = gateway.everything_written()
    for secret in (b"abc123secreto", b"otra-clave", b"galleta-privada", b"clave-en-la-url"):
        assert secret not in written


async def test_repeated_content_is_stored_once(gateway, agent):
    tools = [{"name": f"tool_{n}", "description": "d" * 300} for n in range(20)]
    system = [{"type": "text", "text": "Eres un agente. " * 50}]
    first = {
        "system": system,
        "tools": tools,
        "messages": [{"role": "user", "content": "uno"}],
        "metadata": {"nota": "n" * 300},
        "model": "claude-opus-5-6",
    }
    second = first | {"messages": [*first["messages"], {"role": "user", "content": "dos"}]}
    await send(agent, gateway, first)
    await send(agent, gateway, second)

    calls = await gateway.wait_for_ended_calls(2)
    saved = [gateway.body(call["id"], "request") for call in calls]
    assert sorted(saved, key=str) == sorted([first, second], key=str)
    request_blobs = gateway.query("SELECT DISTINCT hash FROM body_blobs WHERE side = 'request'")
    assert len(request_blobs) == 20 + 1 + 2 + 1


async def test_an_error_inside_the_stream_is_a_provider_error(provider, gateway, agent):
    error = {"type": "overloaded_error", "message": "Overloaded"}
    provider.respond = streams(*message_events("Ho")[:4], event("error", error=error))
    await send(agent, gateway, {})
    (call,) = await gateway.wait_for_ended_calls()
    assert (call["outcome"], call["status"]) == ("provider_error", 200)
    assert gateway.body(call["id"], "response")["error"] == error


@pytest.mark.parametrize(
    "answer",
    [
        answers(200, f"<html>{API_KEY}</html>".encode()),
        streams(b"data: esto no es json " + API_KEY.encode() + b"\n\n"),
        streams(b'data: {"type":"otra_cosa","clave":"' + API_KEY.encode() + b'"}\n\n'),
    ],
)
async def test_an_unknown_format_is_saved_as_text_without_secrets(
    provider, gateway, agent, answer
):
    provider.respond = answer
    assert await send(agent, gateway, None, data=b"no es json") == 200
    (call,) = await gateway.wait_for_ended_calls()
    assert (call["outcome"], call["interpreted"]) == ("ok", 0)
    assert gateway.body(call["id"], "request") == "no es json"
    assert "[REDACTED]" in gateway.body(call["id"], "response")
    assert API_KEY.encode() not in gateway.everything_written()


async def test_calls_continue_while_the_database_fails_and_the_loss_is_noted(gateway, agent):
    await send(agent, gateway, {})
    await gateway.wait_for_ended_calls()
    outside = sqlite3.connect(gateway.database_file)
    for table in ("calls", "recording_gaps"):
        outside.execute(
            f"CREATE TRIGGER broken_{table} BEFORE INSERT ON {table}"
            " BEGIN SELECT RAISE(ABORT, 'disco lleno'); END"
        )
    outside.commit()

    statuses = [await send(agent, gateway, {}) for _ in range(3)]
    assert statuses == [200, 200, 200]
    await asyncio.sleep(0.3)
    for table in ("calls", "recording_gaps"):
        outside.execute(f"DROP TRIGGER broken_{table}")
    outside.commit()
    outside.close()

    gaps = await gateway.rows("SELECT * FROM recording_gaps", 3)
    assert [(gap["agent"], gap["reason"]) for gap in gaps] == [("claude", "storage_error")] * 3
    await send(agent, gateway, {})
    assert len(await gateway.wait_for_ended_calls(2)) == 2


@pytest.mark.parametrize("problem", ["read_only", "damaged"])
async def test_an_unusable_database_does_not_stop_the_gateway(tmp_path, provider, agent, problem):
    gateway = Gateway(tmp_path, provider.url)
    gateway.data.mkdir(parents=True)
    if problem == "damaged":
        gateway.database_file.write_bytes(b"esto no es una base de datos" * 100)
    else:
        sqlite3.connect(gateway.database_file).close()
        gateway.database_file.touch()
        gateway.database_file.chmod(0o400)
    await gateway.start()
    try:
        assert await send(agent, gateway, {}) == 200
        await asyncio.sleep(0.2)
        assert "no está registrando" in (gateway.state / "gateway.log").read_text()
        if problem == "read_only":
            gateway.database_file.chmod(0o600)
            (gap,) = await gateway.rows("SELECT * FROM recording_gaps", 1)
            assert gap["reason"] == "storage_error"
    finally:
        assert await gateway.stop() == 0


async def test_calls_open_when_the_gateway_was_killed_become_incomplete(provider, gateway, agent):
    provider.respond = streams(*message_events("a")[:4], *[b": \n\n"] * 200, pause=0.05)
    response = await agent.post(gateway.url + MESSAGES, json={})
    await gateway.rows("SELECT * FROM calls WHERE outcome = 'in_progress'", 1)
    gateway.kill()
    response.close()

    await gateway.start()
    (call,) = await gateway.wait_for_ended_calls()
    assert call["outcome"] == "incomplete"


async def test_stopping_waits_for_the_active_call_and_saves_it(provider, gateway, agent):
    events = message_events("uno", "dos", "tres")
    provider.respond = streams(*events, pause=0.1)
    async with agent.post(gateway.url + MESSAGES, json={}) as response:
        await response.content.readany()
        stopping = asyncio.create_task(gateway.stop())
        rest = await response.read()
    assert rest.endswith(events[-1])
    assert await stopping == 0
    (call,) = gateway.query("SELECT * FROM calls")
    assert call["outcome"] == "ok"


async def test_stopping_cuts_a_call_that_lasts_more_than_ten_seconds(provider, gateway, agent):
    provider.respond = streams(*message_events("a")[:4], *[b": \n\n"] * 200, pause=0.1)
    async with agent.post(gateway.url + MESSAGES, json={}) as response:
        await response.content.readany()
        started = time.monotonic()
        assert await gateway.stop() == 0
        assert 9 < time.monotonic() - started < 13
    (call,) = gateway.query("SELECT * FROM calls")
    assert call["outcome"] == "incomplete"
    assert gateway.body(call["id"], "response")["content"] == [{"type": "text", "text": "a"}]


async def test_a_stream_too_deep_to_interpret_is_saved_as_text(provider, gateway, agent):
    start, *_, stop = message_events()
    nested = '{"a":' + "[" * 3000 + "]" * 3000 + "}"
    provider.respond = streams(
        start,
        event("content_block_start", index=0, content_block={"type": "tool_use", "input": {}}),
        event(
            "content_block_delta",
            index=0,
            delta={"type": "input_json_delta", "partial_json": nested},
        ),
        stop,
    )
    await send(agent, gateway, {"model": "m"})
    (call,) = await gateway.wait_for_ended_calls()
    assert call["interpreted"] == 0
    assert gateway.body(call["id"], "request") == {"model": "m"}
    assert nested[:100] in json.loads(
        gateway.body(call["id"], "response").split("data: ")[3].split("\n")[0]
    )["delta"]["partial_json"]


async def test_content_that_cannot_be_decompressed_is_noted_as_lost(provider, gateway, agent):
    provider.respond = answers(200, b"ilegible", {"Content-Encoding": "br"})
    await send(agent, gateway, {"model": "m"})
    (gap,) = await gateway.rows("SELECT * FROM recording_gaps", 1)
    (call,) = await gateway.wait_for_ended_calls()
    assert (gap["reason"], gap["call_id"]) == ("interpretation_error", call["id"])
    assert (call["outcome"], call["interpreted"]) == ("ok", 0)
    assert gateway.body(call["id"], "request") == {"model": "m"}


def test_an_unexpected_failure_does_not_stop_the_recording(tmp_path):
    recorder = Recorder(tmp_path / "gateway.db")
    recorder.start()
    for path in ("/imposible-de-guardar-\udcff", "/v1/messages"):
        call = Call("claude", "inference", "POST", path, [])
        recorder.call_ended(UnredactedExchange(call, [], b"{}", [], b"{}", "complete"))
    recorder.stop()

    connection = sqlite3.connect(tmp_path / "gateway.db")
    assert connection.execute("SELECT path FROM calls").fetchall() == [("/v1/messages",)]
    assert connection.execute("SELECT reason FROM recording_gaps").fetchall() == [("storage_error",)]
    connection.close()


async def test_files_are_private_to_the_user(gateway, agent):
    await send(agent, gateway, {})
    await gateway.wait_for_ended_calls()
    for directory in (gateway.data, gateway.state, gateway.config_file.parent):
        assert stat.S_IMODE(directory.stat().st_mode) == 0o700
    files = [*gateway.data.iterdir(), *gateway.state.iterdir()]
    assert {file.name for file in files} >= {"gateway.db", "gateway.db-wal", "gateway.log"}
    assert {stat.S_IMODE(file.stat().st_mode) for file in files} == {0o600}


def test_a_full_queue_keeps_the_metadata_and_notes_the_missing_content(tmp_path):
    recorder = Recorder(tmp_path / "gateway.db", queue_limit=10)
    call = Call("claude", "inference", "POST", "/v1/messages", [])
    call.status = 200
    recorder.call_started(call)
    recorder.call_ended(UnredactedExchange(call, [], b'{"a": "0123456789"}', [], b"", "complete"))
    recorder.start()
    recorder.stop()

    connection = sqlite3.connect(tmp_path / "gateway.db")
    assert connection.execute("SELECT outcome, interpreted FROM calls").fetchall() == [("ok", 0)]
    assert connection.execute("SELECT reason, call_id FROM recording_gaps").fetchall() == [
        ("queue_full", call.id)
    ]
    connection.close()
