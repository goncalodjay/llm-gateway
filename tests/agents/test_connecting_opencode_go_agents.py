import json

import pytest

from tests.agents.test_connecting_claude_code import run

GO = "https://opencode.ai/zen/go/v1"
HERMES = f"""# mis ajustes
model:
  # el de siempre
  default: "deepseek-v4.1-flash"   # rápido
  provider: 'opencode-go'

  base_url: "{GO}" # destino
terminal: {{backend: local}}   # raro
notas: |
  base_url: no es esta
"""
PLACES = {
    "hermes": (".hermes", "config.yaml"),
    "opencode": (".config/opencode", "opencode.json"),
    "pi": (".pi/agent", "models.json"),
}


def a_config(gateway, agent, content=None, name=None):
    folder, usual_name = PLACES[agent]
    home = gateway.home / "config" / "opencode" if agent == "opencode" else None
    profile = home or gateway.user_home / folder
    profile.mkdir(parents=True, exist_ok=True)
    file = profile / (name or usual_name)
    if content is not None:
        file.write_bytes(content.encode())
    return file


@pytest.mark.parametrize(
    ("agent", "original", "connected"),
    [
        ("hermes", HERMES, HERMES.replace(f'"{GO}"', '"{address}"')),
        (
            "hermes",
            "model:\r\n  provider: opencode-go\r\n",
            'model:\r\n  base_url: "{address}"\r\n  provider: opencode-go\r\n',
        ),
        ("hermes", "model: {provider: opencode-go}", None),
        ("hermes", "model:\n  base_url:\n  provider: opencode-go\n", None),
        (
            "opencode",
            '{\n  "provider": {\n    "otro": {}\n  },\n  "mcp": {}\n}\n',
            '{\n  "provider": {\n    "otro": {},\n    "opencode-go": {\n      "options": {\n'
            '        "baseURL": "{address}"\n      }\n    }\n  },\n  "mcp": {}\n}\n',
        ),
        ("opencode", '{"provider": {"opencode-go": {"options": {"timeout": 1}}}}', None),
        ("pi", None, '{"providers": {"opencode-go": {"baseUrl": "{address}"}}}\n'),
    ],
    ids=["comments", "windows", "flow", "blank", "indented", "own-options", "no-file"],
)
async def test_only_the_address_changes_and_disconnecting_gives_back_the_file(
    gateway, agent, original, connected
):
    file = a_config(gateway, agent, original)
    await run(gateway, "connect", agent, "--yes")
    address = f"{gateway.url}/{agent}"
    written = file.read_bytes().decode()
    assert address in written
    if connected is not None:
        assert written == connected.replace("{address}", address)
    assert "ya está conectado" in await run(gateway, "connect", agent, "--yes")
    await run(gateway, "disconnect", agent, "--yes")
    assert (file.read_bytes().decode() if file.exists() else None) == original


async def test_what_cannot_be_connected_is_explained_and_not_touched(gateway):
    async def refused(agent, *files):
        before = [file.read_bytes() for file in files]
        shown = await run(gateway, "connect", agent, "--yes", code=1)
        assert [file.read_bytes() for file in files] == before
        return shown

    assert "Hermes no está instalado" in await refused("hermes")
    other = a_config(gateway, "hermes", HERMES.replace("'opencode-go'", "openrouter"))
    assert 'model.provider es "openrouter"' in await refused("hermes", other)

    commented = a_config(
        gateway, "opencode", '{\n  // mío\n  "provider": {"otro": {}},\n}', "opencode.jsonc"
    )
    options = json.dumps({"options": {"baseURL": f"{gateway.url}/opencode"}})
    fragment = f'dentro de provider:\n"opencode-go": {options}\n'
    assert fragment in await refused("opencode", commented)

    own = json.dumps({"provider": {"opencode-go": {"options": {"baseURL": GO}}}})
    commented.write_text(own)
    plain = a_config(gateway, "opencode", own)
    shown = await refused("opencode", plain, commented)
    assert f"{plain} y en {commented}" in shown


async def test_status_lists_the_five_agents_and_a_later_change_of_provider(gateway):
    file = a_config(gateway, "hermes", HERMES)
    a_config(gateway, "pi")
    await run(gateway, "connect", "hermes", "--yes")
    file.write_text(file.read_text().replace("'opencode-go'", "openrouter"))
    shown = await run(gateway, "status")
    rows = [line.split("  ") for line in shown.splitlines() if "última llamada" in line]
    states = {row[0]: row[2].partition(",")[0] for row in rows}
    assert states == {
        "claude": "no instalado",
        "codex": "no instalado",
        "opencode": "no instalado",
        "hermes": "conectado",
        "pi": "desconectado",
    }
    assert "usa otro proveedor" in shown

    connected = file.read_text()
    for broken in (
        connected.replace("provider: ", "provider: opencode-go\n  provider: "),
        connected.replace("base_url: \"", "base_url: !env \"", 1),
    ):
        file.write_text(broken)
        assert f"{file.parent}  no se puede leer" in await run(gateway, "status")
