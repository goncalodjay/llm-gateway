from contextlib import closing

from llm_gateway.recording.call import Call
from tests.support.api import Api, noon, opened, save_call
from tests.support.conversation import Talk, assistant, user
from tests.support.messages import TEXT, a_message, answers_whole
from tests.support.previous_version import add_call, create_first_version

CACHE = {"cache_control": {"type": "ephemeral"}}
KEY = "sk-ant-api03-Zq8vK2mXw7LpR4tYn6Bc"


async def found(api, text, **query):
    return [item["id"] for item in (await api.get("/search", q=text, **query))["results"]]


async def test_text_is_found_literally_once_per_conversation(provider, gateway, agent):
    reply = "La función está rota"
    provider.respond = answers_whole(a_message(TEXT | {"text": reply}))
    talk, api = Talk(gateway, agent), Api(gateway, agent)
    question = user('sale un "error AND aviso* en foo-bar')
    await talk.call([question], session="a", tools=[{"name": "Read", "description": "secundaria"}])
    marked = question | {"content": [*question["content"][:-1], question["content"][-1] | CACHE]}
    await talk.call([marked, assistant(reply), user("sigue")], session="a")
    await talk.call([question], session="b")
    await talk.sessions()
    await gateway.rows("SELECT id FROM calls WHERE search_pending = 0", 3)
    first, second, other = [
        row["id"] for row in gateway.query("SELECT id FROM calls ORDER BY started_at")
    ]

    for text in ('"error AND', "aviso*", "foo-bar", "ERROR"):
        assert await found(api, text) == [other, first]
    assert await found(api, "funcion esta") == [other, first]
    assert await found(api, "sigue") == [second]
    for absent in ("NOT", "error NOT aviso", "text:error", "secundaria", "bar-foo", "*", '"', "\0"):
        assert await found(api, absent) == []
    assert await found(api, "error", agent="codex") == []

    page = await api.get("/search", q="error", limit="1")
    assert [item["id"] for item in page["results"]] == [other]
    assert "error AND aviso" in page["results"][0]["excerpt"]
    page = await api.get("/search", q="error", limit="1", cursor=page["next_cursor"])
    assert ([item["id"] for item in page["results"]], page["next_cursor"]) == ([first], None)


async def test_every_match_by_hash_comes_before_the_texts_that_mention_it(stopped, api):
    ids = [f"abcd{number}" + "0" * 35 for number in range(3)]
    with opened(stopped) as database:
        for call_id in ids:
            database.save_started(Call("claude", "inference", "POST", "/", [], id=call_id))
        mention, _ = [
            save_call(database, noon(1) + n, session="a", request={"messages": ["abcd", n]})
            for n in range(2)
        ]
    await stopped.start()
    await stopped.rows("SELECT id FROM calls WHERE search_pending = 0 AND outcome = 'ok'", 2)
    seen, cursor = [], {}
    while cursor is not None:
        page = await api.get("/search", q="ABCD", limit="1", **cursor)
        seen += [item["id"] for item in page["results"]]
        cursor = page["next_cursor"] and {"cursor": page["next_cursor"]}
    assert seen == [*ids, mention]


async def test_a_secret_is_never_found(provider, gateway, agent):
    provider.respond = answers_whole(a_message(TEXT | {"text": f"tu clave es {KEY} vale"}))
    await Talk(gateway, agent).call([user(f"usa {KEY} ahora")], session="a")
    await gateway.rows("SELECT id FROM calls WHERE search_pending = 0 AND outcome = 'ok'", 1)
    api = Api(gateway, agent)
    assert len(await found(api, "usa ahora")) == 1
    for text in (KEY, KEY[7:], KEY[-20:], "Zq8vK2mXw7LpR4tYn6Bc"):
        assert await found(api, text) == []
    assert KEY.encode() not in gateway.everything_written()


async def test_previous_content_becomes_searchable_even_if_a_call_is_damaged(stopped, api):
    with closing(create_first_version(stopped.database_file)) as old:
        for name in "abc":
            request = {"messages": [user(f"pregunta {name}")]}
            add_call(old, name * 40, request, a_message(TEXT), started_at=ord(name))
        old.execute(
            "UPDATE blobs SET data = x'00' WHERE hash IN (SELECT hash FROM body_blobs"
            f" WHERE call_id = '{'b' * 40}' AND side = 'request')"
        )
        old.commit()
    await stopped.start()
    await stopped.rows("SELECT id FROM calls WHERE search_pending = 0", 3)
    assert await found(api, "pregunta") == ["c" * 40, "a" * 40]
