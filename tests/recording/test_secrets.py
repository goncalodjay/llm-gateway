import json
import time

import pytest

from llm_gateway.recording.secrets import REDACTED, redact_text

JWT = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTYifQ.c2lnbmF0dXJhLWRlLXBydWViYQ"
PRIVATE_KEY = "-----BEGIN RSA PRIVATE KEY-----\nMIIabc+/=\nZZ\n-----END RSA PRIVATE KEY-----"


@pytest.mark.parametrize(
    ("text", "saved"),
    [
        *(
            (f"antes {key} después", f"antes {REDACTED} después")
            for key in (
                "sk-ant-api03-" + "a1B2" * 10,
                "sk-proj-" + "a1B2" * 10,
                "ghp_" + "a1B2" * 9,
                "gho_" + "a1B2" * 9,
                "ghs_" + "a1B2" * 9,
                "github_pat_" + "a1B2_" * 9,
                "glpat-" + "a1B2" * 5,
                "xoxb-1234567890-abcdef",
                "AKIAIOSFODNN7EXAMPLE",
                "ASIAIOSFODNN7EXAMPLE",
                "AIza" + "a1B2c" * 7,
                JWT,
                PRIVATE_KEY,
            )
        ),
        ("curl -H 'Authorization: Bearer abc.def-123'", f"curl -H 'Authorization: Bearer {REDACTED}'"),
        ("postgres://ana:s3creta@db/x", f"postgres://ana:{REDACTED}@db/x"),
        ("DB_PASSWORD=correcto-caballo", f"DB_PASSWORD={REDACTED}"),
        ('"STRIPE_KEY": "una clave larga"', f'"STRIPE_KEY": "{REDACTED}"'),
        (r"{\"API_TOKEN\": \"valor-largo\"}", rf"{{\"API_TOKEN\": \"{REDACTED}\"}}"),
        ("CLIENT_SECRET='sin cerrar todavia", f"CLIENT_SECRET='{REDACTED}"),
        ("clave cortada -----BEGIN PRIVATE KEY-----\nMIIabc", f"clave cortada {REDACTED}"),
    ],
)
def test_recognizable_secrets_are_replaced(text, saved):
    assert redact_text(text) == saved


@pytest.mark.parametrize("secret", ["sk-ant-api03-" + "a1B2" * 10, "ghp_" + "a1B2" * 9])
@pytest.mark.parametrize("before", ["\n", "\t", "\x01", "%3D"])
def test_a_secret_after_an_escaped_character_is_replaced(secret, before):
    quoted = json.dumps(before + secret)
    assert secret not in redact_text(quoted)
    assert secret not in redact_text(json.dumps(quoted))


def test_an_assignment_after_an_escaped_line_break_is_replaced():
    env_file = json.dumps("DEBUG=1\nAPI_KEY=supersecreto99")
    assert redact_text(env_file) == json.dumps(f"DEBUG=1\nAPI_KEY={REDACTED}")


@pytest.mark.parametrize(
    "fragment", ["A_", "KEY", 'KEY="', "KEY=\\", "eyJ", "://a:", "-----BEGIN PRIVATE KEY-----"]
)
def test_hostile_text_does_not_stall_the_gateway(fragment):
    started = time.perf_counter()
    redact_text(fragment * (200_000 // len(fragment)) + " KEY")
    assert time.perf_counter() - started < 2


@pytest.mark.parametrize(
    "text",
    [
        "max_tokens: 1234567890",
        "task-management-with-a-long-name",
        "https://example.com:8080/ruta?q=1",
        "TOKEN=corto",
        "primary_key = buscar_identificador()",
        "La KEY es importante",
    ],
)
def test_ordinary_text_is_untouched(text):
    assert redact_text(text) == text
