import re
from collections.abc import Iterable
from typing import Any
from urllib.parse import unquote_plus

REDACTED = "[REDACTED]"

_AFTER_ESCAPE = r"(?<=\\[nrtbf])|(?<=\\u[0-9a-fA-F]{4})|(?<=%[0-9a-fA-F]{2})"

_PRIVATE_KEY = re.compile(
    r"-----BEGIN [A-Z0-9 ]{0,40}PRIVATE KEY-----"
    r"(?:(?:(?!-----BEGIN ).)*?-----END [A-Z0-9 ]{0,40}PRIVATE KEY-----|[A-Za-z0-9+/=\\\s]*)",
    re.DOTALL,
)
_PREFIXED_KEY = re.compile(
    rf"(?:(?<![A-Za-z0-9])|{_AFTER_ESCAPE})(?:"
    r"sk-[A-Za-z0-9_-]{20,}"
    r"|gh[pos]_[A-Za-z0-9]{30,}"
    r"|github_pat_[A-Za-z0-9_]{30,}"
    r"|glpat-[A-Za-z0-9_-]{20,}"
    r"|xox[abprs]-[A-Za-z0-9-]{10,}"
    r"|A(?:KIA|SIA)[A-Z0-9]{16}"
    r"|AIza[A-Za-z0-9_-]{35}"
    r")"
)
_JWT = re.compile(r"eyJ[A-Za-z0-9_-]{5,1024}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}")
_BEARER = re.compile(r"(?<=Bearer )[A-Za-z0-9._~+/=-]{8,}")
_URL_PASSWORD = re.compile(r"(?<=://)([^\s/:@]{0,256}:)[^\s/@]{1,512}(?=@)")
_ASSIGNMENT = re.compile(
    rf"(?:\b|{_AFTER_ESCAPE})"
    r"([A-Z0-9_]*(?:KEY|TOKEN|SECRET|PASSWORD)\\*[\"']?\s{0,8}[:=]\s{0,8})"
    r"(?:(\\*[\"'])((?:(?!\2)[^\r\n]){8,}?)(?=\2|[\r\n]|\Z)|[^\s\"'`,;\\]{8,})"
)

_RULES: tuple[tuple[tuple[str, ...], re.Pattern[str], str], ...] = (
    (("PRIVATE KEY",), _PRIVATE_KEY, REDACTED),
    (
        ("sk-", "ghp_", "gho_", "ghs_", "github_pat_", "glpat-", "xox", "AKIA", "ASIA", "AIza"),
        _PREFIXED_KEY,
        REDACTED,
    ),
    (("eyJ",), _JWT, REDACTED),
    (("Bearer ",), _BEARER, REDACTED),
    (("://",), _URL_PASSWORD, rf"\g<1>{REDACTED}"),
    (("KEY", "TOKEN", "SECRET", "PASSWORD"), _ASSIGNMENT, rf"\g<1>\g<2>{REDACTED}"),
)

_CREDENTIAL_HEADERS = frozenset(
    {
        "authorization",
        "cookie",
        "set-cookie",
        "proxy-authorization",
        "chatgpt-account-id",
    }
)
_CREDENTIAL_WORDS = ("token", "secret", "key")


def redact_text(text: str) -> str:
    for hints, pattern, replacement in _RULES:
        if any(hint in text for hint in hints):
            text = pattern.sub(replacement, text)
    return text


def redact_json(value: Any) -> Any:
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, list):
        return [redact_json(item) for item in value]
    if isinstance(value, dict):
        return {redact_text(key): redact_json(item) for key, item in value.items()}
    return value


def redact_headers(headers: Iterable[tuple[str, str]]) -> list[tuple[str, str]]:
    return [
        (name, REDACTED if _names_a_credential(name) else redact_text(value))
        for name, value in headers
    ]


def redact_path(path: str) -> str:
    route, separator, query = path.partition("?")
    parameters = []
    for parameter in query.split("&"):
        name, equals, value = parameter.partition("=")
        if equals and _names_a_credential(unquote_plus(name)):
            value = REDACTED
        parameters.append(f"{name}{equals}{value}")
    return redact_text(route + separator + "&".join(parameters))


def _names_a_credential(name: str) -> bool:
    lowered = name.lower()
    return lowered in _CREDENTIAL_HEADERS or any(word in lowered for word in _CREDENTIAL_WORDS)
