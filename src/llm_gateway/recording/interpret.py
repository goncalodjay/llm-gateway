import json
from typing import Any

from llm_gateway.formats.anthropic import UnknownFormat, assemble_stream
from llm_gateway.formats.encoding import UnreadableBody, decompress
from llm_gateway.recording.call import Call, UnredactedExchange, Headers, Outcome
from llm_gateway.recording.content import StoredBody, split_json, split_text
from llm_gateway.recording.secrets import redact_headers, redact_json, redact_text


def complete_call(exchange: UnredactedExchange) -> dict[str, StoredBody]:
    call = exchange.call
    call.response_headers = redact_headers(exchange.response_headers)
    call.outcome = outcome_of(exchange)

    request, request_understood = _json_or_text(
        _readable(exchange.request_body, exchange.request_headers)
    )
    response, response_understood = _interpret_response(exchange, call)
    call.interpreted = request_understood and response_understood
    bodies = {"request": request, "response": response}
    return {side: body for side, body in bodies.items() if body is not None}


def outcome_of(exchange: UnredactedExchange) -> Outcome:
    if exchange.ended == "unreachable":
        return "gateway_error"
    if exchange.ended == "interrupted":
        return "incomplete"
    if exchange.call.status is not None and exchange.call.status >= 400:
        return "provider_error"
    return "ok"


def _interpret_response(exchange: UnredactedExchange, call: Call) -> tuple[StoredBody | None, bool]:
    text = _readable(exchange.response_body, exchange.response_headers)
    content_type = _header(exchange.response_headers, "content-type")
    if text is None or not content_type.startswith("text/event-stream"):
        return _json_or_text(text)
    try:
        assembled = assemble_stream(text)
    except (UnknownFormat, RecursionError):
        return split_text(redact_text(text)), False
    if call.outcome == "ok" and assembled.failed:
        call.outcome = "provider_error"
    elif call.outcome == "ok" and not assembled.finished:
        call.outcome = "incomplete"
    return split_json(redact_json(assembled.message)), True


def _json_or_text(text: str | None) -> tuple[StoredBody | None, bool]:
    if text is None:
        return None, False
    if text == "":
        return None, True
    try:
        value: Any = json.loads(text)
        return split_json(redact_json(value)), True
    except (ValueError, RecursionError):
        return split_text(redact_text(text)), False


def _readable(body: bytes, headers: Headers) -> str | None:
    try:
        return decompress(body, _header(headers, "content-encoding")).decode("utf-8", "replace")
    except UnreadableBody:
        return None


def _header(headers: Headers, wanted: str) -> str:
    return ",".join(value for name, value in headers if name.lower() == wanted)
