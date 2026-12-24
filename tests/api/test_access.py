import json

from llm_gateway.recording.call import Call
from tests.support.api import noon, opened, save_call

ROUTES = (
    "/summary",
    "/agents/claude",
    "/sessions",
    "/sessions/{session_id}",
    "/turns/{turn_id}",
    "/calls/{id}",
    "/calls/{id}/parts/messages",
    "/search?q=visible",
    "/events",
    "/no-existe",
)


async def test_no_route_answers_without_the_token(stopped, api, agent):
    with opened(stopped) as database:
        save_call(database, noon(0), 1, session="s", request={"messages": ["visible"]})
    await stopped.start()
    await api.get("/summary")
    (call,) = stopped.query("SELECT id, session_id, turn_id FROM calls")
    wrong = api.headers["Authorization"][:-1]
    for route in ROUTES:
        url = f"{stopped.url}/api/v1{route.format(**call)}"
        for given in ("", "Bearer ", "Bearer x", wrong, f"{wrong}\u00f1", wrong.split()[1]):
            for method in ("GET", "POST"):
                async with agent.request(method, url, headers={"Authorization": given}) as response:
                    assert response.status == 401
                    assert json.loads(await response.read())["error"]["code"] == "unauthorized"
        foreign = api.headers | {"Host": "gateway.example"}
        async with agent.get(url, headers=foreign) as response:
            assert (response.status, "visible" in await response.text()) == (403, False)
        async with agent.post(url, headers=api.headers) as response:
            assert response.status == (404 if route == "/no-existe" else 405)


async def test_the_token_is_private_and_lasts_until_it_is_deleted(stopped, api):
    file = stopped.state / "api-token"
    await stopped.start()
    first = file.read_text()
    assert file.stat().st_mode & 0o777 == 0o600
    file.unlink()
    file.write_text(first)
    await stopped.stop()
    await stopped.start()
    assert (file.read_text(), file.stat().st_mode & 0o777) == (first, 0o600)
    before = api.headers
    file.unlink()
    async with api.client.get(f"{stopped.url}/api/v1/sessions", headers=before) as response:
        assert response.status in (200, 503)
    await stopped.stop()
    await stopped.start()
    assert api.headers != before


async def test_wrong_requests_say_what_is_wrong(stopped, api):
    ids = ["abcd1" + "0" * 35, "abcd2" + "0" * 35]
    with opened(stopped) as database:
        for call_id in ids:
            database.save_started(Call("claude", "inference", "POST", "/", [], id=call_id))
    await stopped.start()
    for path, query, parameter in (
        ("/summary", {"period": "ayer"}, "period"),
        ("/sessions", {"agent": "kiro"}, "agent"),
        ("/sessions", {"limit": "201"}, "limit"),
        ("/sessions", {"limit": "²"}, "limit"),
        ("/sessions", {"cursor": "W10="}, "cursor"),
        ("/search", {"q": "  "}, "q"),
    ):
        status, body = await api.answer(path, **query)
        assert (status, body["error"]["code"]) == (400, "invalid_parameter")
        assert body["error"]["parameter"] == parameter
    unknown = ("/agents/kiro", "/sessions/ffff", "/calls/abc", "/calls/zzzz", "/calls/abcd1/parts/x")
    for path in unknown:
        status, body = await api.answer(path)
        assert (status, body["error"]["code"]) == (404, "not_found")
    status, body = await api.answer("/calls/abcd")
    assert (status, body["error"]["code"], body["error"]["candidates"]) == (409, "ambiguous", ids)
