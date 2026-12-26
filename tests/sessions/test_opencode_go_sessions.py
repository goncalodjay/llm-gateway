import asyncio

from tests.support.chat import SESSION, TOOLS, chat_answer, used_tool, user
from tests.support.conversation import DISTINCT_START_SECONDS, Talk, outline
from tests.support.provider import streams

PARENT = "x-opencode-parent-session-id"


async def converse(gateway, provider, agent, name, calls):
    for system, messages, reason, headers in calls:
        provider.respond = streams(*chat_answer("Vale", reason=reason))
        tools = TOOLS if system != "título" else []
        messages = [{"role": "system", "content": system}, *messages]
        async with agent.post(
            f"{gateway.url}/{name}/v1/chat/completions",
            json={"model": "glm-5.4", "messages": messages, "tools": tools},
            headers=headers,
        ) as response:
            await response.read()
        await asyncio.sleep(DISTINCT_START_SECONDS)


async def test_the_same_identifier_in_three_agents_is_three_sessions_with_what_was_typed(
    gateway, provider, agent
):
    sent = {
        "hermes": "Hola\n\n<memory-context>\nrecuerdos\n</memory-context>",
        "opencode": [
            {"type": "text", "text": 'Called the Read tool with the following input: {"a":1}'},
            {"type": "text", "text": "<path>/a</path>\n<content>\n1: x\n</content>"},
            {"type": "text", "text": "Hola"},
            {"type": "text", "text": "<system-reminder>\nModo plan\n</system-reminder>\n"},
        ],
        "pi": [{"type": "text", "text": '<file name="/a">\nx\n</file>\nHola'}],
    }
    projects = {
        "hermes": "Current working directory: /home/u/app",
        "opencode": "<env>\n  Working directory: /home/u/app\n</env>",
        "pi": "<cwd>\n/home/u/app\n</cwd>",
    }
    for name, content in sent.items():
        question = {"role": "user", "content": content}
        calls = [
            (projects[name], [question], "tool_calls", {SESSION: "la-misma"}),
            (projects[name], [question, *used_tool(1)], "stop", {SESSION: "la-misma"}),
        ]
        await converse(gateway, provider, agent, name, calls)

    talk = Talk(gateway, agent)
    talk.sent = 6
    sessions = await talk.sessions()
    assert [session["agent"] for session in sessions] == list(sent)
    assert [session["project"] for session in sessions] == ["/home/u/app"] * 3
    assert [outline(session) for session in sessions] == [[("Hola", 2)]] * 3


async def test_what_opencode_does_on_its_own_stays_in_the_turn_that_caused_it(
    gateway, provider, agent
):
    main = {SESSION: "ses_1"}
    subagent = {SESSION: "ses_2", PARENT: "ses_1"}
    first = [user("Investiga"), *used_tool(1)]
    compacted = [
        user("What did we do so far?"),
        {"role": "assistant", "content": "Resumen"},
        user("Continue if you have next steps, or stop and ask for clarification if you are"),
    ]
    calls = [
        ("título", [user("Generate a title:"), user("Investiga")], "stop", main),
        ("agente", first[:1], "tool_calls", main),
        ("agente", [user("Lee la nota")], "stop", subagent),
        ("agente", first, "tool_calls", main),
        ("título", [user("Here is the conversation so far")], "stop", main),
        ("agente", compacted, "stop", main),
        ("agente", [*compacted, user("Otra cosa")], "stop", main),
    ]
    await converse(gateway, provider, agent, "opencode", calls)
    talk = Talk(gateway, agent)
    talk.sent = len(calls)
    (session,) = await talk.sessions()
    assert outline(session) == [("Investiga", 6), ("Otra cosa", 1)]
    threads = gateway.query("SELECT thread, subagent_id FROM calls ORDER BY started_at, id")
    assert [tuple(row.values()) for row in threads][1:4] == [
        ("main", None),
        ("subagent", "ses_2"),
        ("main", None),
    ]
