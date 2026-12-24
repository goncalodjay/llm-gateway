import errno
import os
import shutil
import socket
import subprocess
import sys
from pathlib import Path

from llm_gateway.files import replace_file
from llm_gateway.service.health import gateway_responds, wait_until_it_responds

NAME = "llm-gateway.service"
START_SECONDS = 10
DIRECTORY_VARIABLES = ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME")


class ServiceError(Exception):
    pass


def install(port: int) -> None:
    _require_systemd()
    unit = _unit(_executable())
    working = is_active() and gateway_responds(port)
    if not working and _is_busy(port) and not is_active():
        raise ServiceError(f"El puerto {port} ya lo usa otro programa. No se ha cambiado nada")
    file = _unit_file()
    changed = not file.exists() or file.read_text(encoding="utf-8") != unit
    if changed:
        file.parent.mkdir(parents=True, exist_ok=True)
        replace_file(file, unit.encode(), 0o644)
    _systemctl("daemon-reload")
    _systemctl("enable", NAME)
    _systemctl("restart" if changed or not working else "start", NAME)
    if not wait_until_it_responds(port, START_SECONDS):
        raise ServiceError(
            f"El servicio no respondió en {START_SECONDS} s."
            f" Mira por qué con: journalctl --user -u {NAME}"
        )


def uninstall() -> bool:
    _require_systemd()
    file = _unit_file()
    if not file.exists():
        return False
    _systemctl("disable", "--now", NAME)
    file.unlink()
    _systemctl("daemon-reload")
    return True


def is_active() -> bool:
    try:
        return _run("is-active", "--quiet", NAME).returncode == 0
    except OSError:
        return False


def _unit(executable: Path) -> str:
    kept = [
        f"Environment={_quoted(f'{name}={os.environ[name]}')}\n"
        for name in DIRECTORY_VARIABLES
        if os.path.isabs(os.environ.get(name, ""))
    ]
    return (
        "[Unit]\n"
        "Description=LLM Gateway\n"
        "StartLimitIntervalSec=0\n"
        "\n"
        "[Service]\n"
        f"ExecStart={_quoted(str(executable))} serve\n"
        f"{''.join(kept)}"
        "Restart=always\n"
        "RestartSec=2\n"
        "UMask=0077\n"
        "\n"
        "[Install]\n"
        "WantedBy=default.target\n"
    )


def _quoted(text: str) -> str:
    escaped = text.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%")
    return f'"{escaped}"'


def _executable() -> Path:
    executable = Path(sys.executable).absolute().parent / "llm-gateway"
    if not executable.exists():
        raise ServiceError(f"No se encuentra {executable}. Instala antes el programa")
    return executable


def _unit_file() -> Path:
    return Path.home() / ".config" / "systemd" / "user" / NAME


def _is_busy(port: int) -> bool:
    with socket.socket() as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind(("127.0.0.1", port))
        except OSError as error:
            return error.errno == errno.EADDRINUSE
    return False


def _require_systemd() -> None:
    if shutil.which("systemctl") is None or _run("show-environment").returncode != 0:
        raise ServiceError(
            "No hay un systemd de usuario disponible. Puedes arrancarlo a mano: llm-gateway serve"
        )


def _systemctl(*arguments: str) -> None:
    result = _run(*arguments)
    if result.returncode != 0:
        raise ServiceError(f"systemctl {arguments[0]} falló: {result.stderr.strip()}")


def _run(*arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["systemctl", "--user", *arguments], capture_output=True, text=True)
