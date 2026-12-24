import hmac
import secrets
from pathlib import Path

from llm_gateway.files import PRIVATE, replace_file


class ApiToken:
    def __init__(self, value: str) -> None:
        self._expected = value.encode()

    def authorizes(self, authorization: str) -> bool:
        scheme, _, received = authorization.partition(" ")
        given = received.strip().encode("utf-8", "surrogateescape")
        return hmac.compare_digest(given, self._expected) and scheme.lower() == "bearer"


def load_or_create_token(file: Path) -> ApiToken:
    try:
        file.chmod(PRIVATE)
        saved = file.read_text(encoding="ascii", errors="replace").strip()
    except FileNotFoundError:
        saved = ""
    if not saved:
        saved = secrets.token_urlsafe(32)
        replace_file(file, f"{saved}\n".encode())
    return ApiToken(saved)
