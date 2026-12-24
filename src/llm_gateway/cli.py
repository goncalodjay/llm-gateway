import argparse
import asyncio
import errno
import logging
import os
import sys
import traceback
from logging.handlers import RotatingFileHandler

from llm_gateway.config import ConfigError, Paths, load_config
from llm_gateway.server import serve


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="llm-gateway", description="Registra las llamadas a modelos de tus agentes de código."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    serve_command = commands.add_parser("serve", help="arranca el gateway")
    serve_command.add_argument("--port", type=_port, help="puerto local (por defecto 8377)")
    arguments = parser.parse_args()
    return _serve(arguments.port)


def _port(text: str) -> int:
    port = int(text)
    if not 1 <= port <= 65535:
        raise argparse.ArgumentTypeError("debe ser un número entre 1 y 65535")
    return port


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
