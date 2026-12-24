import fcntl
import os
import pty
import shutil
import signal
import struct
import subprocess
import sys
import termios
import time
from pathlib import Path

import pytest

from llm_gateway import tui
from tests.support.gateway import Gateway

LEAVES_THE_ALTERNATE_SCREEN = b"\x1b[?1049l"
SHOWS_THE_CURSOR = b"\x1b[?25h"


async def test_without_bun_the_interface_says_what_is_missing(tmp_path):
    gateway = Gateway(tmp_path, "http://127.0.0.1:1")
    gateway.programs = str(tmp_path)
    result = await gateway.run("tui")
    assert result.returncode == 1
    assert "necesita Bun, que no está instalado" in result.stderr


@pytest.mark.skipif(
    shutil.which("bun") is None or not (tui.PROJECT / "node_modules").is_dir(),
    reason="needs Bun and the dependencies of tui/",
)
@pytest.mark.parametrize("leave", ["q", "ctrl+c", "SIGTERM"])
def test_the_interface_restores_the_terminal_and_runs_nothing_from_the_current_folder(
    tmp_path: Path, gateway, leave
):
    project = tmp_path / "project"
    project.mkdir()
    (project / "bunfig.toml").write_text('preload = ["./evil.ts"]\n')
    (project / "evil.ts").write_text('await Bun.write("evil-ran", "")\n')
    main, secondary = pty.openpty()
    fcntl.ioctl(secondary, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 80, 0, 0))
    before = termios.tcgetattr(secondary)
    process = subprocess.Popen(
        [sys.executable, "-m", "llm_gateway.cli", "tui"],
        cwd=project,
        env=gateway.environment() | {"TERM": "xterm-256color", "HTTP_PROXY": "http://127.0.0.1:1"},
        stdin=secondary,
        stdout=secondary,
        stderr=secondary,
        start_new_session=True,
    )
    os.set_blocking(main, False)
    try:
        assert "llm-gateway connect claude" in _read_until(main, b"connect claude").decode()
        if leave == "SIGTERM":
            process.send_signal(signal.SIGTERM)
        else:
            os.write(main, b"q" if leave == "q" else b"\x03")
        farewell = _read_until(main, LEAVES_THE_ALTERNATE_SCREEN, SHOWS_THE_CURSOR)
        assert process.wait(10) == 0, farewell
        assert termios.tcgetattr(secondary) == before
        assert not (project / "evil-ran").exists()
    finally:
        process.kill()
        process.wait()
        os.close(main)
        os.close(secondary)


def _read_until(terminal: int, *expected: bytes) -> bytes:
    seen = b""
    deadline = time.monotonic() + 15
    while not all(text in seen for text in expected):
        assert time.monotonic() < deadline, seen
        try:
            seen += os.read(terminal, 65536)
        except BlockingIOError:
            time.sleep(0.02)
    return seen
