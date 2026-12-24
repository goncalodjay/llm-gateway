import argparse
import asyncio
import errno
import json
import logging
import os
import re
import sys
import traceback
from logging.handlers import RotatingFileHandler

from llm_gateway.config import ConfigError, Paths, load_config
from llm_gateway.formats.breakdown import PART_NAMES
from llm_gateway.reprice import CannotReprice, reprice
from llm_gateway.server import serve
from llm_gateway.show import SHORTEST_PREFIX, CannotShow, show

CONTROLS_JSON_LEAVES_RAW = re.compile("[\x7f-\x9f]")


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="llm-gateway", description="Registra las llamadas a modelos de tus agentes de código."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    serve_command = commands.add_parser("serve", help="arranca el gateway")
    serve_command.add_argument("--port", type=_port, help="puerto local (por defecto 8377)")
    show_command = commands.add_parser(
        "show", help="muestra una sesión, una consulta o una llamada"
    )
    show_command.add_argument("hash", type=_hash_prefix, help="hash o su comienzo")
    show_command.add_argument("--part", choices=PART_NAMES, help="parte de la llamada")
    commands.add_parser("reprice", help="pone precio a las llamadas que no tenían tarifa")
    arguments = parser.parse_args()
    if arguments.command == "show":
        return _show(arguments.hash, arguments.part)
    if arguments.command == "reprice":
        return _reprice()
    return _serve(arguments.port)


def _port(text: str) -> int:
    port = int(text)
    if not 1 <= port <= 65535:
        raise argparse.ArgumentTypeError("debe ser un número entre 1 y 65535")
    return port


def _hash_prefix(text: str) -> str:
    if len(text) < SHORTEST_PREFIX:
        raise argparse.ArgumentTypeError(f"escribe al menos {SHORTEST_PREFIX} caracteres")
    return text.lower()


def _show(id_prefix: str, part: str | None) -> int:
    os.umask(0o077)
    try:
        shown = show(Paths.from_environment().database, id_prefix, part)
    except CannotShow as error:
        return _fail(str(error))
    text = _safe_for_a_terminal(json.dumps(shown, ensure_ascii=False, indent=2)) + "\n"
    try:
        sys.stdout.buffer.write(text.encode("utf-8", "backslashreplace"))
        sys.stdout.buffer.flush()
    except BrokenPipeError:
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
    return 0


def _reprice() -> int:
    os.umask(0o077)
    try:
        result = reprice(Paths.from_environment())
    except CannotReprice as error:
        return _fail(str(error))
    print(f"Llamadas con precio nuevo: {result.resolved}. Siguen sin tarifa: {result.remaining}.")
    return 0


def _safe_for_a_terminal(json_text: str) -> str:
    return CONTROLS_JSON_LEAVES_RAW.sub(lambda match: f"\\u{ord(match[0]):04x}", json_text)


def _serve(requested_port: int | None) -> int:
    os.umask(0o077)
    paths = Paths.from_environment()
    try:
        config = load_config(paths.config_file)
        paths.create_private_directories()
        _log_to(paths)
    except (ConfigError, OSError) as error:
        return _fail(str(error))
    port = config.port if requested_port is None else requested_port
    try:
        asyncio.run(serve(port, config.upstreams, paths))
    except OSError as error:
        if error.errno == errno.EADDRINUSE:
            return _fail(f"El puerto {port} ya está en uso")
        return _fail(f"No se pudo escuchar en el puerto {port}: {error.strerror}")
    return 0


class FormatterWithoutExceptionMessages(logging.Formatter):
    def formatException(self, ei) -> str:
        error_type, _, trace = ei
        frames = "".join(traceback.format_tb(trace))
        return f"{frames}{getattr(error_type, '__name__', 'Exception')}"


def _log_to(paths: Paths) -> None:
    handlers = [
        logging.StreamHandler(),
        RotatingFileHandler(paths.log, maxBytes=5_000_000, backupCount=2, encoding="utf-8"),
    ]
    for handler in handlers:
        handler.setFormatter(
            FormatterWithoutExceptionMessages("%(asctime)s %(levelname)s %(message)s")
        )
    logging.basicConfig(level=logging.INFO, handlers=handlers)


def _fail(message: str) -> int:
    print(message, file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
