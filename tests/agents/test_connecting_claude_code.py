import json

import pytest

from llm_gateway.agents import connection as connection_module
from llm_gateway.agents.connection import AgentConnections
from llm_gateway.config import Config, Paths
from tests.support.provider import FakeProvider

KEY = "ANTHROPIC_BASE_URL"
DIRECT = "http://127.0.0.1:1"


def a_profile(gateway, content=None, name=".claude"):
    profile = gateway.user_home / name
    profile.mkdir()
    settings = profile / "settings.json"
    if content is not None:
        raw = content if isinstance(content, bytes) else json.dumps(content).encode()
        settings.write_bytes(raw)
        settings.chmod(0o640)
    return settings


async def run(gateway, *arguments, code=0):
    result = await gateway.run(*arguments)
    assert result.returncode == code, result.stderr
    assert "Traceback" not in result.stderr
    return result.stdout + result.stderr


@pytest.mark.parametrize(
    "original",
    [
        b'{"theme":"dark"}',
        b"{}",
        b"{ }\n",
        b'{\n  "theme": "dark",\n  "size": 1.50,\n  "list": [1, 2]\n}\n',
        '{\r\n\t"env": {\r\n\t\t"OTRA": "\\u00f1 ñ"\r\n\t},\r\n\t"theme": "dark"\r\n}'.encode(),
        b'{"env": {}, "theme": "dark"}',
        b'{"env": {"ANTHROPIC_BASE_URL": "http:\\/\\/127.0.0.1:1", "B": "2"}}',
    ],
)
async def test_disconnecting_gives_back_the_original_file(gateway, original):
    settings = a_profile(gateway, original)
    await run(gateway, "connect", "claude", "--yes")
    connected = json.loads(settings.read_bytes())
    assert connected["env"][KEY] == f"{gateway.url}/claude"
    before = json.loads(original)
    assert connected | {"env": None} == before | {"env": None}
    assert connected["env"] | {KEY: None} == before.get("env", {}) | {KEY: None}
    assert settings.stat().st_mode & 0o777 == 0o640

    assert "ya está conectado" in await run(gateway, "connect", "claude", "--yes")
    await run(gateway, "disconnect", "claude", "--yes")
    assert settings.read_bytes() == original
    assert settings.stat().st_mode & 0o777 == 0o640
    assert "No hay nada" in await run(gateway, "disconnect", "claude", "--yes")


async def test_what_the_user_edits_after_connecting_is_kept(gateway):
    settings = a_profile(gateway, {"theme": "dark"})
    await run(gateway, "connect", "claude", "--yes")
    edited = json.loads(settings.read_text()) | {"theme": "light", "nuevo": True}
    edited["env"]["OTRA"] = "1"
    settings.write_text(json.dumps(edited, indent=2))
    await run(gateway, "disconnect", "claude", "--yes")
    expected = {"theme": "light", "env": {"OTRA": "1"}, "nuevo": True}
    assert json.loads(settings.read_text()) == expected

    await run(gateway, "connect", "claude", "--yes")
    changed = settings.read_text().replace(f"{gateway.url}/claude", "https://otra.example")
    settings.write_text(changed)
    assert "se cambió a mano" in await run(gateway, "disconnect", "claude", "--yes")
    assert settings.read_text() == changed
    assert "No hay nada" in await run(gateway, "disconnect", "claude", "--yes")


async def test_the_previous_address_receives_the_calls_and_is_the_only_one(
    gateway, provider, agent
):
    company = FakeProvider(respond=provider.respond)
    async with company.running():
        first = a_profile(gateway, {"env": {KEY: f"{company.url}/base/"}})
        second = a_profile(gateway, {"theme": "dark"}, ".claude-otro")
        await run(gateway, "connect", "claude", "--yes")
        async with agent.post(f"{gateway.url}/claude/v1/messages", json={}) as response:
            await response.read()
        assert [call.path for call in company.received] == ["/base/v1/messages"]
        assert provider.received == []

        message = await run(
            gateway, "connect", "claude", "--config-dir", str(second.parent), "--yes", code=1
        )
        assert "un destino por agente" in message
        assert json.loads(second.read_text()) == {"theme": "dark"}

        await run(gateway, "disconnect", "claude", "--yes")
        assert json.loads(first.read_text()) == {"env": {KEY: f"{company.url}/base/"}}
        async with agent.post(f"{gateway.url}/claude/v1/messages", json={}) as response:
            await response.read()
        assert (len(company.received), len(provider.received)) == (2, 0)

        await gateway.stop()
        (gateway.state / "connections.json").write_text("{")
        await gateway.start()
        async with agent.post(f"{gateway.url}/claude/v1/messages", json={}) as response:
            assert response.status == 502
        assert (len(company.received), len(provider.received)) == (2, 0)


async def test_nothing_changes_when_it_cannot_connect(gateway):
    settings = a_profile(gateway, b'{\n  "theme": \n}')
    assert "línea 3" in await run(gateway, "connect", "claude", "--yes", code=1)
    assert settings.read_bytes() == b'{\n  "theme": \n}'

    settings.write_text('{"env": {"ANTHROPIC_BASE_URL": "ftp://x"}}')
    assert "no es http" in await run(gateway, "connect", "claude", "--yes", code=1)
    settings.write_text("{}")
    assert "--yes" in await run(gateway, "connect", "claude", code=2)
    await gateway.stop()
    assert "service install" in await run(gateway, "connect", "claude", "--yes", code=1)
    assert settings.read_text() == "{}"
    assert not (gateway.state / "connections.json").exists()


@pytest.mark.parametrize("retry", ["connect", "disconnect"])
def test_an_interruption_before_writing_is_recovered(tmp_path, monkeypatch, retry):
    paths = Paths(tmp_path / "config", tmp_path / "data", tmp_path / "state")
    connections = AgentConnections(paths, Config(8377, {"claude": DIRECT}))
    original = '{"env": {"ANTHROPIC_BASE_URL": "https://previa.example"}}'
    settings = tmp_path / "settings.json"
    settings.write_text(original)
    write = connection_module.replace_file

    def interrupted(file, *arguments):
        if file == settings:
            raise KeyboardInterrupt
        write(file, *arguments)

    monkeypatch.setattr(connection_module, "replace_file", interrupted)
    with pytest.raises(KeyboardInterrupt):
        connections.connect(connections.plan("claude", tmp_path))
    monkeypatch.setattr(connection_module, "replace_file", write)
    (noted,) = connections.connected()

    if retry == "connect":
        connections.connect(connections.plan("claude", tmp_path))
        assert "127.0.0.1:8377/claude" in settings.read_text()
        (noted,) = connections.connected()
    connections.disconnect(noted)
    assert (settings.read_text(), connections.connected()) == (original, ())


async def test_every_profile_is_disconnected_with_the_gateway_stopped_and_the_data_damaged(gateway):
    linked = gateway.user_home / "dotfiles.json"
    linked.write_text('{"theme": "dark"}')
    settings = a_profile(gateway)
    settings.symlink_to(linked)
    created = a_profile(gateway, name=".claude-nuevo")
    outside = a_profile(gateway, {}, "aparte")
    for file in (settings, created, outside):
        await run(gateway, "connect", "claude", "--config-dir", str(file.parent), "--yes")
        assert f"{gateway.url}/claude" in file.read_text()
    by_hand = a_profile(gateway, {"env": {KEY: f"{gateway.url}/claude"}}, ".claude-a-mano")

    await gateway.stop()
    gateway.database_file.write_bytes(b"no es una base" * 100)
    valid_config = gateway.config_file.read_text()
    gateway.config_file.write_text("port = ")
    await run(gateway, "disconnect", "--all", "--yes")
    assert settings.is_symlink()
    assert linked.read_text() == '{"theme": "dark"}'
    assert (created.exists(), outside.read_text()) == (False, "{}")

    gateway.config_file.write_text(valid_config)
    await run(gateway, "disconnect", "--all", "--yes")
    assert json.loads(by_hand.read_text()) == {"env": {}}


async def test_status_shows_each_profile_and_what_was_not_recorded(gateway, agent):
    a_profile(gateway, {"theme": "dark"})
    a_profile(gateway, {}, ".claude-b")
    changed = a_profile(gateway, {}, ".claude-c")
    for name in (".claude", ".claude-c"):
        directory = str(gateway.user_home / name)
        await run(gateway, "connect", "claude", "--config-dir", directory, "--yes")
    changed.write_text('{"env": {"ANTHROPIC_BASE_URL": "https://otra.example"}}')
    async with agent.post(f"{gateway.url}/claude/v1/messages", json={}) as response:
        await response.read()
    await gateway.wait_for_ended_calls()

    shown = await run(gateway, "status")
    rows = [line.split("  ") for line in shown.splitlines() if line.startswith("claude ")]
    assert [row[2] for row in rows] == ["conectado", "desconectado", "modificado a mano"]
    assert all(row[3].startswith("última llamada: 20") for row in rows)
    assert "últimas 24 h: 0" in shown
    await gateway.stop()
    assert "no responde" in await run(gateway, "status", code=3)
