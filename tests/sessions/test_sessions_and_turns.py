import asyncio

import pytest

from tests.support.conversation import (
    CONTEXT,
    ENVIRONMENT,
    Talk,
    answer_as_asked,
    assistant,
    outline,
    used_tool,
    user,
)

SUMMARY = "This session is being continued from a previous conversation that ran out of context."


@pytest.fixture
def talk(provider, gateway, agent):
    provider.respond = answer_as_asked
    return Talk(gateway, agent)


async def test_a_turn_holds_every_call_its_user_message_caused(talk):
    history = [user("Arregla el test"), ENVIRONMENT]
    await talk.call(history, session="s1", stop="tool_use")
    await talk.call([user("Pon un título: Arregla el test")], session="s1", tools=[])
    history += used_tool(1)
    await talk.call(history, session="s1", stop="tool_use")
    history += used_tool(2)
    await talk.call(history, session="s1")
    history += [assistant("Hecho"), {"role": "user", "content": CONTEXT}]
    await talk.call(history, session="s1")
    history += [assistant("Sigue hecho"), user("gracias")]
    await talk.call(history, session="s1")
    await talk.call(history, session="s1", route="/v1/messages/count_tokens")

    (session,) = await talk.sessions()
    assert outline(session) == [("Arregla el test", 5), ("gracias", 1)]
    assert (session["agent"], session["origin"], session["project"], session["call_count"]) == (
        "claude",
        "reported",
        "/home/u/dev/app",
        6,
    )
    turn = await talk.show(session["turns"][0]["id"])
    assert [call["thread"] for call in turn["calls"]] == ["main", "secondary"] + ["main"] * 3
    last = await talk.show(turn["calls"][-1]["id"])
    assert last["type"] == "call"
    assert (last["turn_id"], last["session_id"]) == (turn["id"], session["id"])
    assert turn["duration_ms"] >= last["times"]["duration_ms"]
    assert (turn["type"], turn["order"]) == ("turn", 1)


async def test_subagent_calls_stay_in_the_turn_that_launched_them(talk):
    main = [user("Investiga")]
    await talk.call(main, session="s1", stop="tool_use")
    for subagent, parent in (("a1", None), ("a2", "a1")):
        history = [user(f"Encargo de {subagent}")]
        for step in range(2):
            await talk.call(history, session="s1", subagent=subagent, parent=parent)
            history = history + used_tool(step)
    main += [assistant("Lanzados"), user("mientras tanto")]
    await talk.call(main, session="s1")
    for subagent, parent in (("a1", None), ("a2", "a1")):
        await talk.call(
            [user(f"Encargo de {subagent}"), *used_tool(0), *used_tool(1)],
            session="s1",
            subagent=subagent,
            parent=parent,
        )

    (session,) = await talk.sessions()
    assert outline(session) == [("Investiga", 7), ("mientras tanto", 1)]
    calls = (await talk.show(session["turns"][0]["id"]))["calls"]
    named = [(call["subagent_id"], call["parent_subagent_id"]) for call in calls]
    assert sorted(named, key=str) == sorted(
        [(None, None)] + [("a1", None)] * 3 + [("a2", "a1")] * 3, key=str
    )


async def test_the_same_text_is_a_new_turn_unless_the_history_was_compacted_midway(talk):
    history = [user("empieza"), assistant("Voy"), user("continúa")]
    await talk.call(history, session="s1")
    history += [assistant("Sigo"), user("continúa")]
    await talk.call(history, session="s1", stop="tool_use")
    await talk.call([user(SUMMARY), user("continúa")], session="s1")

    (session,) = await talk.sessions()
    assert outline(session) == [("continúa", 1), ("continúa", 2)]


async def test_simultaneous_sessions_never_mix_even_with_identical_calls(talk):
    history = [user("hola")]
    await asyncio.gather(*(talk.call(history, session=name) for name in ("s1", "s2") * 3))
    sessions = await talk.sessions()
    assert [outline(session) for session in sessions] == [[("hola", 3)]] * 2
    calls = [
        call["id"]
        for session in sessions
        for call in (await talk.show(session["turns"][0]["id"]))["calls"]
    ]
    assert len(set(calls)) == 6


async def test_calls_that_end_before_the_one_that_opens_the_turn_belong_to_it(talk):
    await talk.call([user("antes")], session="s1")
    history = [user("antes"), assistant("Hecho"), user("hola")]
    slow = asyncio.create_task(talk.call(history, session="s1", pause=0.6))
    await asyncio.sleep(0.2)
    await talk.call([user("Pon un título")], session="s1", tools=[])
    await talk.call([user("Encargo")], session="s1", subagent="a1")
    await slow
    (session,) = await talk.sessions()
    assert outline(session) == [("antes", 1), ("hola", 3)]
    calls = (await talk.show(session["turns"][1]["id"]))["calls"]
    assert [call["thread"] for call in calls] == ["main", "secondary", "subagent"]


async def test_calls_the_agent_makes_on_its_own_never_open_a_turn(talk):
    web_search = [{"type": "web_search_20250305", "name": "web_search"}]
    side_question = "<system-reminder>This is a side question from the user. Answer it."
    history = [user("Busca la versión")]
    await talk.call(history, session="s1", stop="tool_use")
    search = [user("Perform a web search for the query: python")]
    await talk.call(search, session="s1", tools=web_search)
    aside = {
        "role": "user",
        "content": [
            {"type": "text", "text": side_question},
            {"type": "text", "text": "¿qué hora es?"},
        ],
    }
    await talk.call([*history, aside], session="s1")
    history += used_tool(1)
    await talk.call(history, session="s1")
    history += [assistant("Es la 3.14")]
    await talk.call([*history, user("[SUGGESTION MODE: Suggest what comes next.]")], session="s1")
    await talk.call([*history, user("gracias")], session="s1")

    (session,) = await talk.sessions()
    assert outline(session) == [("Busca la versión", 5), ("gracias", 1)]


async def test_a_message_typed_after_interrupting_a_tool_or_compacting_opens_a_turn(talk):
    history = [user("continúa")]
    await talk.call(history, session="s1", stop="tool_use")
    request, interrupted = used_tool(1)
    interrupted["content"] += [
        {"type": "text", "text": "[Request interrupted by user for tool use]\n"},
        {"type": "text", "text": "continúa"},
    ]
    history += [request, interrupted]
    await talk.call(history, session="s1", stop="tool_use")
    await talk.call([*history, *used_tool(2)], session="s1")
    compacted = [
        CONTEXT,
        f"{SUMMARY}\n\nSe arregló el test.",
        "<local-command-caveat>Ejecutado en local.</local-command-caveat>\n",
        "<command-name>/compact</command-name>\n<command-args></command-args>\n",
        "<local-command-stdout>Compacted</local-command-stdout>\n",
        "sigue",
    ]
    blocks = [{"type": "text", "text": text} for text in compacted]
    await talk.call([{"role": "user", "content": blocks}], session="s1")

    (session,) = await talk.sessions()
    assert outline(session) == [("continúa", 1), ("continúa", 2), ("sigue", 1)]


async def test_without_an_identifier_the_longest_known_history_decides_the_session(talk):
    first = [user("hola")]
    left = [*first, assistant("A"), user("sigue por aquí")]
    right = [*first, assistant("B"), user("sigue por allá")]
    await talk.call(first)
    await talk.call(left)
    await talk.call(right)
    await talk.call([*left, assistant("C"), user("más")])
    await talk.call(first)
    await talk.call([*right, assistant("D"), user("menos")])

    sessions = await talk.sessions()
    assert [session["origin"] for session in sessions] == ["inferred"] * 3
    assert [outline(session) for session in sessions] == [
        [("hola", 1), ("sigue por aquí", 1), ("más", 1)],
        [("sigue por allá", 1), ("menos", 1)],
        [("hola", 1)],
    ]


async def test_a_total_with_an_unpriced_call_is_partial(talk):
    history = [user("hola")]
    await talk.call(history, session="s1", tokens=2500)
    await talk.call(history, session="s1", tokens=5000)
    await talk.call(history, session="s1", model="modelo-raro")
    (session,) = await talk.sessions()
    (turn,) = session["turns"]
    assert turn["cost"] == {"usd": "0.03", "partial": True, "unpriced_calls": 1}
    assert (turn["tokens"]["input_tokens"], turn["tokens"]["partial"]) == (8500, False)
