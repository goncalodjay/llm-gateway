from collections.abc import Iterable

from multidict import CIMultiDict, CIMultiDictProxy

from llm_gateway.formats.encoding import READABLE_ENCODINGS

_HOP_BY_HOP = frozenset(
    {
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "proxy-connection",
        "te",
        "trailer",
        "transfer-encoding",
        "upgrade",
    }
)


def request_headers(headers: CIMultiDictProxy[str]) -> CIMultiDict[str]:
    forwarded = _end_to_end(headers, also_dropped=("host", "content-length", "expect"))
    accepted = forwarded.popall("Accept-Encoding", None)
    if accepted is not None:
        forwarded["Accept-Encoding"] = _readable_encodings(accepted)
    return forwarded


def handshake_request_headers(headers: CIMultiDictProxy[str]) -> CIMultiDict[str]:
    return _without_websocket(request_headers(headers))


def handshake_response_headers(headers: CIMultiDictProxy[str]) -> CIMultiDict[str]:
    return _without_websocket(response_headers(headers))


def _without_websocket(headers: CIMultiDict[str]) -> CIMultiDict[str]:
    return CIMultiDict(
        (name, value)
        for name, value in headers.items()
        if not name.lower().startswith("sec-websocket-")
    )


def response_headers(headers: CIMultiDictProxy[str]) -> CIMultiDict[str]:
    return _end_to_end(headers)


def _end_to_end(
    headers: CIMultiDictProxy[str], also_dropped: Iterable[str] = ()
) -> CIMultiDict[str]:
    dropped = {*_HOP_BY_HOP, *also_dropped}
    for value in headers.getall("Connection", ()):
        dropped.update(name.strip().lower() for name in value.split(","))
    return CIMultiDict(
        (name, value) for name, value in headers.items() if name.lower() not in dropped
    )


def _readable_encodings(accepted: list[str]) -> str:
    offers = [offer.strip() for value in accepted for offer in value.split(",")]
    readable = [
        offer for offer in offers if offer.split(";")[0].strip().lower() in READABLE_ENCODINGS
    ]
    return ", ".join(readable) or "identity"
