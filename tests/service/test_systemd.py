import json
import socket

import pytest

from tests.support.gateway import Gateway

SYSTEMCTL = """#!/bin/sh
echo "$@" >> "{log}"
case "$2" in is-active) test -e "{active}";; esac
"""


@pytest.fixture
def with_systemd(tmp_path):
    programs = tmp_path / "bin"
    programs.mkdir()
    command = programs / "systemctl"
    log = tmp_path / "systemctl.log"
    command.write_text(SYSTEMCTL.format(log=log, active=tmp_path / "active"))
    command.chmod(0o755)

    def use(gateway):
        gateway.programs = str(programs)
        gateway.unit = gateway.user_home / ".config/systemd/user/llm-gateway.service"
        gateway.asked = lambda: [line.split()[1] for line in log.read_text().splitlines()]
        return gateway

    return use


async def test_installing_again_only_restarts_a_changed_service(tmp_path, gateway, with_systemd):
    with_systemd(gateway)
    (tmp_path / "active").touch()
    for action in ("restart", "start"):
        result = await gateway.run("service", "install")
        assert (result.returncode, gateway.asked()[-1]) == (0, action), result.stderr
    unit = gateway.unit.read_text()
    for line in ("Restart=always", "RestartSec=2", "StartLimitIntervalSec=0", "UMask=0077"):
        assert line in unit.splitlines()
    assert f'Environment="XDG_DATA_HOME={gateway.home}/data"' in unit

    profile = gateway.user_home / ".claude"
    profile.mkdir()
    (profile / "settings.json").write_text(json.dumps({"theme": "dark"}))
    assert (await gateway.run("connect", "claude", "--yes")).returncode == 0
    refused = await gateway.run("service", "uninstall")
    assert (refused.returncode, "disconnect --all" in refused.stderr) == (1, True)
    assert gateway.unit.exists()
    await gateway.run("disconnect", "--all", "--yes")
    for message in ("Los datos se conservan", "No estaba instalado"):
        result = await gateway.run("service", "uninstall")
        assert (result.returncode, message in result.stdout) == (0, True)
    assert (gateway.unit.exists(), gateway.database_file.exists()) == (False, True)


async def test_it_explains_why_it_cannot_install(tmp_path, with_systemd):
    gateway = Gateway(tmp_path, "http://127.0.0.1:1")
    gateway.programs = "/no/existe"
    result = await gateway.run("service", "install")
    assert (result.returncode, "llm-gateway serve" in result.stderr) == (1, True)

    with_systemd(gateway)
    with socket.socket() as other:
        other.bind(("127.0.0.1", gateway.port))
        other.listen()
        result = await gateway.run("service", "install")
    assert (result.returncode, "ya lo usa otro programa" in result.stderr) == (1, True)
    assert not gateway.unit.exists()
