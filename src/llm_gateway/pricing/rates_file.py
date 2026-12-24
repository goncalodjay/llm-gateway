import logging
import os
from importlib.resources import files
from pathlib import Path
from tempfile import NamedTemporaryFile

from llm_gateway.pricing.rates import InvalidRates, Rates, parse_rates

log = logging.getLogger(__name__)


class RatesFile:
    def __init__(self, file: Path) -> None:
        self._file = file
        self._seen: tuple[int, ...] | None = None
        self._last_valid: Rates | None = None

    def current(self) -> Rates:
        version = self._version()
        if version is not None and version != self._seen:
            self._seen = version
            try:
                self._last_valid = read_rates(self._file)
            except (InvalidRates, OSError) as error:
                in_use = "las del programa" if self._last_valid is None else "las anteriores"
                log.error("Tarifas no válidas, se usan %s. %s", in_use, error)
        if self._last_valid is None:
            self._last_valid = parse_rates(_packaged_text())
        return self._last_valid

    def create_if_missing(self) -> None:
        if self._file.exists():
            return
        try:
            _create_whole(self._file, _packaged_text())
        except OSError as error:
            log.warning("No se pudo crear %s: %s", self._file, error.strerror)

    def _version(self) -> tuple[int, ...] | None:
        try:
            status = self._file.stat()
        except OSError:
            return None
        return status.st_mtime_ns, status.st_ctime_ns, status.st_size, status.st_ino


def read_rates(file: Path) -> Rates:
    try:
        return parse_rates(file.read_text(encoding="utf-8"))
    except UnicodeDecodeError as error:
        raise InvalidRates(f"{file} no es texto UTF-8") from error
    except InvalidRates as error:
        raise InvalidRates(f"{file}: {error}") from error


def _packaged_text() -> str:
    return files("llm_gateway.pricing").joinpath("rates.toml").read_text(encoding="utf-8")


def _create_whole(file: Path, text: str) -> None:
    with NamedTemporaryFile("w", encoding="utf-8", dir=file.parent, prefix=".rates-") as draft:
        draft.write(text)
        draft.flush()
        os.fsync(draft.fileno())
        try:
            os.link(draft.name, file)
        except FileExistsError:
            pass
