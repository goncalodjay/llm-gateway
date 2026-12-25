import json

from tests.support.codex import (
    SESSION,
    answering,
    completed,
    connection,
    converse,
    create,
    created,
)

SUBAGENT = "22222222-0000-0000-0000-000000000002"


async def test_subagents_and_housekeeping_do_not_open_turns(gateway, provider, agent):
    def answered(name):
        return [created(name), completed(name, "Hecho")]

    provider.respond = answering(answered("r1"), answered("r2"), answered("r3"))
    tools = [{"type": "custom", "name": "exec"}]
    injected = "<environment_context>\n<cwd>/casa/a&amp;b</cwd>\n</environment_context>"
    first = create("arregla el error", tools=tools)
    first["input"].insert(0, create(injected)["input"][0])
    compaction = create("resume", previous_response_id="r1") | {
        "client_metadata": {"x-codex-turn-metadata": json.dumps({"request_kind": "compact"})}
    }
    async with connection(agent, gateway) as socket:
        last = create("ahora prueba", previous_response_id="r1", tools=tools)
        await converse(socket, first, compaction, last)
        await gateway.wait_for_ended_calls(3)
    provider.respond = answering(answered("r4"))
    async with connection(agent, gateway, **{"thread-id": SUBAGENT}) as socket:
        await converse(socket, create("busca el archivo"))
        await gateway.wait_for_ended_calls(4)

    turns = await gateway.rows("SELECT id, user_text FROM turns ORDER BY started_at", 2)
    assert [turn["user_text"] for turn in turns] == ["arregla el error", "ahora prueba"]
    calls = await gateway.rows(
        "SELECT * FROM calls WHERE grouping_pending = 0 ORDER BY started_at", 4
    )
    assert [call["thread"] for call in calls] == ["main", "secondary", "main", "subagent"]
    assert calls[3]["subagent_id"] == SUBAGENT
    assert calls[3]["turn_id"] == turns[1]["id"]
    [session] = gateway.query("SELECT * FROM sessions")
    assert session["project"] == "/casa/a&b"
    assert SESSION in json.dumps(session)
