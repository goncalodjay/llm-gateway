import asyncio
import gzip
import json
import time
from compression import zstd

import aiohttp
import pytest

from tests.support.gateway import Gateway, free_port
from tests.support.provider import answers, message_events, streams, text_delta

MESSAGES = "/claude/v1/messages?beta=true"


async def raw_request(gateway, request_line, headers="", body=b"") -> bytes:
    reader, writer = await asyncio.open_connection("127.0.0.1", gateway.port)
    head = f"{request_line}\r\nHost: 127.0.0.1:{gateway.port}\r\nConnection: close\r\n{headers}\r\n"
    writer.write(head.encode() + body)
    try:
        return await asyncio.wait_for(reader.read(), timeout=5)
    finally:
        writer.close()


async def test_each_event_reaches_the_agent_as_soon_as_it_is_emitted(provider, gateway, agent):
    events = message_events("uno")[:3]
    provider.respond = streams(*events, pause=0.2)
    arrivals = []
    received = b""
    async with agent.post(gateway.url + MESSAGES, json={}) as response:
        async for chunk in response.content.iter_any():
            arrivals.append(time.monotonic())
            received += chunk

    assert received == b"".join(events)
    assert len(arrivals) == 3
    assert arrivals[1] - arrivals[0] > 0.1


async def test_the_request_reaches_the_provider_unchanged(provider, gateway, agent):
    body = b'{ "model":"claude-opus-5-6",  "messages": [] , "n": 1.0 }'
    headers = {
        "Authorization": "Bearer abc123secreto",
        "anthropic-beta": "oauth-2025-04-20,otra",
        "anthropic-version": "2023-06-01",
        "User-Agent": "claude-cli/2.1",
        "Accept-Encoding": "gzip, br, zstd;q=0.5",
        "Connection": "keep-alive, X-Solo-Un-Salto",
        "X-Solo-Un-Salto": "1",
    }
    async with agent.post(
        gateway.url + "/claude/v1/a%2Fb?beta=true&x=%20y", data=body, headers=headers
    ) as response:
        await response.read()

    (request,) = provider.received
    assert request.method == "POST"
    assert request.path == "/v1/a%2Fb?beta=true&x=%20y"
    assert request.body == body
    assert request.headers["host"] == provider.url.removeprefix("http://")
    for name in ("authorization", "anthropic-beta", "anthropic-version", "user-agent"):
        assert request.headers[name] == {k.lower(): v for k, v in headers.items()}[name]
    assert request.headers["accept-encoding"] == "gzip, zstd;q=0.5"
    assert "x-solo-un-salto" not in request.headers


async def test_no_headers_are_added_to_a_minimal_request(provider, gateway):
    await raw_request(gateway, "GET /claude/v1/models HTTP/1.1")
    assert set(provider.received[0].headers) == {"host"}


async def test_an_unreadable_encoding_becomes_identity(provider, gateway, agent):
    async with agent.get(gateway.url + "/claude/v1/models", headers={"Accept-Encoding": "br"}):
        pass
    assert provider.received[0].headers["accept-encoding"] == "identity"


async def test_a_provider_error_arrives_identical_and_is_not_retried(provider, gateway, agent):
    body = b'{"type":"error","error":{"type":"rate_limit_error","message":"despacio"}}'
    provider.respond = answers(
        429, body, {"retry-after": "7", "anthropic-ratelimit-unified-status": "rejected"}
    )
    async with agent.post(gateway.url + MESSAGES, json={}) as response:
        assert response.status == 429
        assert response.headers["retry-after"] == "7"
        assert response.headers["anthropic-ratelimit-unified-status"] == "rejected"
        assert "aiohttp" in response.headers["Server"]
        assert await response.read() == body

    (call,) = await gateway.wait_for_ended_calls()
    assert (call["outcome"], call["status"]) == ("provider_error", 429)
    assert len(provider.received) == 1


async def test_a_redirect_is_returned_without_following_it(provider, gateway, agent):
    provider.respond = answers(302, b"", {"Location": "/otro"})
    async with agent.post(gateway.url + MESSAGES, json={}, allow_redirects=False) as response:
        assert (response.status, response.headers["Location"]) == (302, "/otro")
    assert len(provider.received) == 1


async def test_an_unreachable_provider_answers_502(tmp_path, agent):
    gateway = Gateway(tmp_path, f"http://127.0.0.1:{free_port()}")
    await gateway.start()
    try:
        async with agent.post(gateway.url + MESSAGES, json={}) as response:
            assert response.status == 502
            assert await response.json() == {
                "type": "error",
                "error": {
                    "type": "api_error",
                    "message": "llm-gateway: no se pudo contactar con el proveedor",
                },
            }
        (call,) = await gateway.wait_for_ended_calls()
        assert (call["outcome"], call["status"]) == ("gateway_error", None)
    finally:
        await gateway.stop()


async def test_when_the_agent_cancels_the_provider_connection_closes(provider, gateway, agent):
    start = message_events()[:2]
    provider.respond = streams(*start, text_delta("texto a medias"), *[b": \n\n"] * 200, pause=0.05)
    response = await agent.post(gateway.url + MESSAGES, json={})
    received = b""
    while b"a medias" not in received:
        received += await response.content.readany()
    response.close()

    await asyncio.wait_for(provider.disconnected.wait(), timeout=1)
    (call,) = await gateway.wait_for_ended_calls()
    assert call["outcome"] == "incomplete"
    stored = gateway.body(call["id"], "response")
    assert stored["content"] == [{"type": "text", "text": "texto a medias"}]


async def test_a_connection_cut_by_the_provider_is_cut_for_the_agent(provider, gateway, agent):
    events = message_events("hola")[:4]

    async def cut(request):
        response = aiohttp.web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await response.prepare(request)
        for chunk in events:
            await response.write(chunk)
        await asyncio.sleep(0.1)
        request.transport.abort()
        return response

    provider.respond = cut
    received = b""
    with pytest.raises(aiohttp.ClientPayloadError):
        async with agent.post(gateway.url + MESSAGES, json={}) as response:
            async for chunk in response.content.iter_any():
                received += chunk

    assert received == b"".join(events)
    (call,) = await gateway.wait_for_ended_calls()
    assert (call["outcome"], call["interpreted"]) == ("incomplete", 1)


async def test_a_stream_that_ends_without_message_stop_is_incomplete(provider, gateway, agent):
    provider.respond = streams(*message_events("hola")[:-1])
    async with agent.post(gateway.url + MESSAGES, json={}) as response:
        await response.read()
    (call,) = await gateway.wait_for_ended_calls()
    assert call["outcome"] == "incomplete"


@pytest.mark.parametrize(
    ("encoding", "compress"), [("gzip", gzip.compress), ("zstd", zstd.compress)]
)
async def test_a_compressed_answer_arrives_compressed_and_is_saved_readable(
    provider, gateway, agent, encoding, compress
):
    compressed = compress(b"".join(message_events("Hola")))
    provider.respond = streams(compressed[:20], compressed[20:], headers={"Content-Encoding": encoding})
    async with agent.post(gateway.url + MESSAGES, json={}) as response:
        assert response.headers["Content-Encoding"] == encoding
        assert await response.read() == compressed
    (call,) = await gateway.wait_for_ended_calls()
    assert gateway.body(call["id"], "response")["content"][0]["text"] == "Hola"


async def test_a_compressed_request_is_forwarded_as_sent(provider, gateway, agent):
    compressed = zstd.compress(b'{"model":"m"}')
    async with agent.post(
        gateway.url + MESSAGES, data=compressed, headers={"Content-Encoding": "zstd"}
    ) as response:
        await response.read()
    assert provider.received[0].body == compressed
    (call,) = await gateway.wait_for_ended_calls()
    assert gateway.body(call["id"], "request") == {"model": "m"}


async def test_a_30_mib_request_is_forwarded_whole(provider, gateway, agent):
    body = json.dumps({"messages": [{"role": "user", "content": "á" * (15 * 1024 * 1024)}]})
    body = json.dumps(json.loads(body), ensure_ascii=False).encode()
    async with agent.post(gateway.url + MESSAGES, data=body) as response:
        assert response.status == 200
        await response.read()
    assert provider.received[0].body == body
    assert (await gateway.wait_for_ended_calls())[0]["interpreted"] == 1


async def test_only_local_hosts_are_served(provider, gateway, agent):
    for path in (MESSAGES, "/healthz"):
        async with agent.get(gateway.url + path, headers={"Host": "evil.example"}) as response:
            assert response.status == 403
    async with agent.get(
        gateway.url + "/healthz", headers={"Host": f"localhost:{gateway.port}"}
    ) as response:
        assert response.status == 200
        assert set(await response.json()) == {"status", "version"}
    assert provider.received == []


@pytest.mark.parametrize(
    "headers",
    [
        {"Origin": "https://evil.example"},
        {"Origin": "null"},
        {"Sec-Fetch-Site": "cross-site"},
        {"Sec-Fetch-Site": "same-site"},
    ],
)
async def test_a_website_open_in_the_browser_is_rejected(provider, gateway, agent, headers):
    async with agent.post(gateway.url + MESSAGES, data=b"{}", headers=headers) as response:
        assert response.status == 403
    assert provider.received == []


@pytest.mark.parametrize("target", ["http://127.0.0.1:{port}/claude/v1/x", "/%63laude/v1/x"])
async def test_an_address_that_hides_the_agent_is_rejected(provider, gateway, target):
    answer = await raw_request(gateway, f"GET {target.format(port=gateway.port)} HTTP/1.1")
    assert answer.startswith(b"HTTP/1.1 400 ")
    assert provider.received == []


async def test_a_dropped_connection_is_not_retried(provider, gateway, agent):
    async with agent.get(gateway.url + "/claude/v1/models") as response:
        await response.read()

    async def drop(request):
        request.transport.abort()
        return aiohttp.web.Response()

    provider.respond = drop
    async with agent.get(gateway.url + "/claude/v1/models") as response:
        assert response.status == 502
    assert len(provider.received) == 2


async def test_the_body_is_sent_without_waiting_for_the_provider_to_ask_for_it(provider, gateway):
    await raw_request(
        gateway,
        "POST /claude/v1/messages HTTP/1.1",
        "Expect: 100-continue\r\nContent-Length: 2\r\n",
        b"{}",
    )
    (request,) = provider.received
    assert request.body == b"{}"
    assert "expect" not in request.headers


async def test_an_unknown_agent_is_not_found(provider, gateway, agent):
    async with agent.post(gateway.url + "/otro/v1/messages", json={}) as response:
        assert response.status == 404
    assert provider.received == []


async def test_the_connection_probe_is_forwarded_as_auxiliary(provider, gateway, agent):
    provider.respond = answers(200, b"")
    async with agent.head(gateway.url + "/claude/api/hello") as response:
        assert response.status == 200
    assert (provider.received[0].method, provider.received[0].path) == ("HEAD", "/api/hello")
    (call,) = await gateway.wait_for_ended_calls()
    assert (call["kind"], call["outcome"]) == ("auxiliary", "ok")
