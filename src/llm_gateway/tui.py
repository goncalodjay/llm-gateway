import os
import shutil
import sys
from pathlib import Path

from llm_gateway.config import Paths

PROJECT = Path(__file__).parents[2] / "tui"


class CannotOpenTui(Exception):
    pass


def open_tui(paths: Paths, port: int) -> None:
    bun = shutil.which("bun")
    if bun is None:
        raise CannotOpenTui("La interfaz necesita Bun, que no está instalado: https://bun.sh")
    if not (PROJECT / "src" / "main.tsx").is_file():
        raise CannotOpenTui(
            "La interfaz solo está en la instalación editable: uv tool install --editable ."
        )
    if not (PROJECT / "node_modules").is_dir():
        raise CannotOpenTui(
            "Faltan las dependencias de la interfaz. Instálalas con: "
            f"bun install --frozen-lockfile --cwd '{PROJECT}'"
        )
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise CannotOpenTui("La interfaz necesita un terminal")
    # Bun loads bunfig.toml and .env from the current directory, which may be anyone's project.
    os.chdir(PROJECT)
    os.execve(
        bun,
        [
            bun,
            "--no-install",
            "src/main.tsx",
            f"--url=http://127.0.0.1:{port}",
            f"--token-file={paths.api_token}",
            f"--config-file={paths.config_file}",
        ],
        # Bun sends even local requests, with the token, to the proxy in HTTP_PROXY.
        os.environ | {"NO_PROXY": "127.0.0.1", "no_proxy": "127.0.0.1"},
    )
