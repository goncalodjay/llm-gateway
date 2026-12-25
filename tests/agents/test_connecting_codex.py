import tomllib

import pytest

from tests.agents.test_connecting_claude_code import run


def a_config(gateway, content=None):
    profile = gateway.user_home / ".codex"
    profile.mkdir()
    file = profile / "config.toml"
    if content is not None:
        file.write_bytes(content.encode())
    return file


@pytest.mark.parametrize(
    "original",
    [
        '# mis ajustes\nmodel = "gpt-6-sol"  # el bueno\n\n'
        '[tui]\ntheme = "x"\n\n[projects."/a b"]\nt = 1\n',
        '[tui]\nopenai_base_url = "de otra tabla"\n',
        "a = 1\r\n\r\n[t]\r\nb = 2",
        "openai_base_url = 'http://127.0.0.1:1/v1' # empresa\nmodel = \"x\"\n",
        "",
    ],
    ids=["comments", "first-table", "windows", "own-address", "empty"],
)
async def test_disconnecting_gives_back_the_original_file(gateway, original):
    file = a_config(gateway, original)
    await run(gateway, "connect", "codex", "--yes")
    connected = tomllib.loads(file.read_bytes().decode())
    assert connected.pop("openai_base_url") == f"{gateway.url}/codex"
    before = tomllib.loads(original)
    before.pop("openai_base_url", None)
    assert connected == before
    assert "ya está conectado" in await run(gateway, "connect", "codex", "--yes")
    await run(gateway, "disconnect", "codex", "--yes")
    assert file.read_bytes() == original.encode()


async def test_without_a_file_it_is_created_and_what_cannot_be_connected_is_not_touched(gateway):
    file = a_config(gateway)
    await run(gateway, "connect", "codex", "--yes")
    assert tomllib.loads(file.read_text()) == {"openai_base_url": f"{gateway.url}/codex"}
    await run(gateway, "disconnect", "codex", "--yes")
    assert not file.exists()

    for content, explanation in (
        ('model = "x"\nmodel = \n', "no es un TOML válido"),
        ('model_provider = "ollama"\n', "model_provider"),
        ('[openai_base_url]\na = 1\n', "openai_base_url"),
    ):
        file.write_text(content)
        assert explanation in await run(gateway, "connect", "codex", "--yes", code=1)
        assert file.read_text() == content
