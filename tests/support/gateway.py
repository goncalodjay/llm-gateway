import asyncio
import json
import os
import signal
import socket
import sqlite3
import subprocess
import sys
import time
from compression import zstd
from pathlib import Path
from typing import Any

import aiohttp

from llm_gateway.storage.database import Database

OWN_PROFILES = (
    "CLAUDE_CONFIG_DIR",
    "CODEX_HOME",
    "HERMES_HOME",
    "OPENCODE_CONFIG_DIR",
    "PI_CODING_AGENT_DIR",
)
UPSTREAM_PATHS = {"claude": "", "codex": "", "opencode": "/v1", "hermes": "/v1", "pi": "/v1"}


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


class Gateway:
    def __init__(self, home: Path, upstream: str) -> None:
        self.home = home
        self.port = free_port()
        self.url = f"http://127.0.0.1:{self.port}"
        self.data = home / "data" / "llm-gateway"
        self.state = home / "state" / "llm-gateway"
        self.database_file = self.data / "gateway.db"
        self.config_file = home / "config" / "llm-gateway" / "config.toml"
        self.rates_file = home / "config" / "llm-gateway" / "rates.toml"
        self.config_file.parent.mkdir(parents=True, exist_ok=True)
        self.config_file.write_text(
            f"port = {self.port}\n"
            + "".join(
                f'[agents.{agent}]\nupstream = "{upstream}{path}"\n'
                for agent, path in UPSTREAM_PATHS.items()
            )
        )
        self.user_home = home / "user"
        self.user_home.mkdir(exist_ok=True)
        self.programs = os.environ["PATH"]
        self.process: subprocess.Popen[str] | None = None

    def launch(self) -> subprocess.Popen[str]:
        return subprocess.Popen(
            self._command("serve", "--port", str(self.port)),
            env=self.environment(),
            stderr=subprocess.PIPE,
            text=True,
        )

    async def show(self, *arguments: str) -> subprocess.CompletedProcess[str]:
        return await self.run("show", *arguments)

    async def run(self, *arguments: str) -> subprocess.CompletedProcess[str]:
        return await asyncio.to_thread(
            subprocess.run,
            self._command(*arguments),
            env=self.environment(),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=20,
        )

    def _command(self, *arguments: str) -> list[str]:
        return [sys.executable, "-m", "llm_gateway.cli", *arguments]

    def environment(self) -> dict[str, str]:
        inherited = {k: v for k, v in os.environ.items() if k not in OWN_PROFILES}
        return inherited | {
            "HOME": str(self.user_home),
            "PATH": self.programs,
            "XDG_CONFIG_HOME": str(self.home / "config"),
            "XDG_DATA_HOME": str(self.home / "data"),
            "XDG_STATE_HOME": str(self.home / "state"),
        }

    async def start(self) -> None:
        self.process = self.launch()
        async with aiohttp.ClientSession() as session:
            for _ in range(200):
                try:
                    async with session.get(f"{self.url}/healthz") as response:
                        assert response.status == 200
                        return
                except aiohttp.ClientConnectionError:
                    assert self.process.poll() is None, self.process.stderr.read()
                    await asyncio.sleep(0.05)
        raise AssertionError("the gateway did not start")

    async def stop(self) -> int:
        if self.process is None:
            return 0
        self.process.send_signal(signal.SIGTERM)
        code = await asyncio.to_thread(self.process.wait, 20)
        self.process.stderr.close()
        self.process = None
        return code

    def kill(self) -> None:
        self.process.kill()
        self.process.wait()
        self.process.stderr.close()
        self.process = None

    def query(self, sql: str) -> list[dict[str, Any]]:
        connection = sqlite3.connect(f"{self.database_file.as_uri()}?mode=rw", uri=True)
        connection.row_factory = sqlite3.Row
        try:
            return [dict(row) for row in connection.execute(sql)]
        finally:
            connection.close()

    def body(self, call_id: str, side: str) -> Any:
        database = Database(self.database_file)
        try:
            return database.read_body(call_id, side)
        finally:
            database.close()

    async def wait_for_ended_calls(self, count: int = 1) -> list[dict[str, Any]]:
        found = await self.rows(
            "SELECT * FROM calls WHERE outcome != 'in_progress' ORDER BY started_at, id", count
        )
        return found

    async def rows(self, sql: str, count: int) -> list[dict[str, Any]]:
        deadline = time.monotonic() + 10
        found: list[dict[str, Any]] = []
        while time.monotonic() < deadline:
            try:
                found = self.query(sql)
            except sqlite3.OperationalError:
                found = []
            if len(found) >= count:
                return found
            await asyncio.sleep(0.03)
        raise AssertionError(f"expected {count} rows, found {found}")

    def everything_written(self) -> bytes:
        written = b"".join(
            file.read_bytes()
            for directory in (self.data, self.state)
            for file in directory.rglob("*")
            if file.is_file()
        )
        blobs = [zstd.decompress(row["data"]) for row in self.query("SELECT data FROM blobs")]
        rest = [json.dumps(self.query(f"SELECT * FROM {t}")) for t in ("calls", "bodies")]
        return written + b"\n".join(blobs) + "\n".join(rest).encode()
