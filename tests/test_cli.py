import logging
import sys

import pytest

from llm_gateway.cli import FormatterWithoutExceptionMessages
from tests.support.gateway import Gateway


async def test_a_busy_port_is_reported(gateway):
    process = gateway.launch()
    _, errors = process.communicate(timeout=20)
    assert process.returncode == 1
    assert f"El puerto {gateway.port} ya está en uso" in errors


def test_an_impossible_port_is_reported(tmp_path):
    gateway = Gateway(tmp_path, "http://127.0.0.1:1")
    gateway.port = 70000
    process = gateway.launch()
    _, errors = process.communicate(timeout=20)
    assert process.returncode != 0
    assert "debe ser un número entre 1 y 65535" in errors


@pytest.mark.parametrize(
    ("settings", "complaint"),
    [
        ("port = ", "no es un TOML válido"),
        ("port = 'ocho'", "port debe ser un número"),
        ("[agents.claude]\nupstream = 'ftp://x'", "agents.claude.upstream"),
        ("[agents]\nclaude = 3", "agents.claude.upstream"),
    ],
)
def test_an_invalid_configuration_is_reported(tmp_path, settings, complaint):
    gateway = Gateway(tmp_path, "http://127.0.0.1:1")
    gateway.config_file.write_text(settings)
    process = gateway.launch()
    _, errors = process.communicate(timeout=20)
    assert process.returncode == 1
    assert complaint in errors


def test_the_log_omits_exception_messages_that_may_quote_a_credential():
    header = "Authorization: Bearer abc123secreto"
    try:
        raise ValueError(header)
    except ValueError:
        record = logging.LogRecord("x", logging.ERROR, "x", 1, "Fallo", None, sys.exc_info())
    logged = FormatterWithoutExceptionMessages().format(record)
    assert "ValueError" in logged
    assert "abc123secreto" not in logged
