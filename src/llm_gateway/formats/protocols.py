import re
from types import ModuleType

from llm_gateway.formats import anthropic, chat, responses, unknown

_PROTOCOLS = {"chat/completions": chat, "messages": anthropic, "responses": responses}
_KNOWN_ROUTE = re.compile(rf"(?:/v1)*/(?P<protocol>{'|'.join(_PROTOCOLS)})(?P<rest>/.*)?")
_GOOGLE_ROUTE = re.compile(r"(?:/v1(?:beta)?)*(/models/[^/]+:(?:g|streamG)enerateContent)")


def protocol_of(path: str) -> ModuleType:
    known = _KNOWN_ROUTE.fullmatch(_without_query(path))
    return unknown if known is None else _PROTOCOLS[known["protocol"]]


def is_inference(path: str) -> bool:
    if google_route(path) is not None:
        return True
    known = _KNOWN_ROUTE.fullmatch(_without_query(path))
    return known is not None and known["rest"] is None


def google_route(path: str) -> str | None:
    found = _GOOGLE_ROUTE.fullmatch(_without_query(path))
    return found and found[1]


def _without_query(path: str) -> str:
    return path.partition("?")[0]
