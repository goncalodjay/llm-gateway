import json
from bisect import bisect_left
from dataclasses import dataclass, replace
from typing import Any

from llm_gateway.formats import anthropic
from llm_gateway.formats.breakdown import Breakdown
from llm_gateway.formats.common import UnknownFormat
from llm_gateway.formats.encoding import UnreadableBody, decompress
from llm_gateway.formats.protocols import protocol_of
from llm_gateway.recording.call import Call, Headers, Outcome, UnredactedExchange
from llm_gateway.recording.content import StoredBody, split_json, split_text
from llm_gateway.recording.secrets import redact_headers, redact_json, redact_text


@dataclass(frozen=True)
class Interpretation:
    bodies: dict[str, StoredBody]
    content_lost: bool
    request: Any


@dataclass(frozen=True)
class _Side:
    body: StoredBody | None
    value: Any
    understood: bool
    output_confirmed: bool = True


def complete_call(exchange: UnredactedExchange) -> Interpretation:
    call = exchange.call
    call.response_headers = redact_headers(exchange.response_headers)
    call.outcome = outcome_of(exchange)

    request_text = _readable(exchange.request_body, exchange.request_headers)
    response_text = _readable(exchange.response_body, exchange.response_headers)
    request = _json_or_text(request_text)
    response = _interpret_response(response_text, exchange, call)
    call.interpreted = request.understood and response.understood
    if call.kind == "inference":
        call.breakdown = protocol_of(call.agent).break_down(
            request.value, response.value, output_confirmed=response.output_confirmed
        )
        call.interpreted = call.interpreted and call.breakdown.recognized
    call.link = protocol_of(call.agent).link_of(request.value, response.value)
    bodies = {"request": request.body, "response": response.body}
    return Interpretation(
        bodies={side: body for side, body in bodies.items() if body is not None},
        content_lost=request_text is None or response_text is None,
        request=request.value,
    )


def break_down_saved(
    request: Any, response: Any, *, was_interpreted: bool, output_known: bool | None
) -> Breakdown:
    stopped = isinstance(response, dict) and response.get("stop_reason") is not None
    output_confirmed = stopped if output_known is None else output_known
    breakdown = anthropic.break_down(request, response, output_confirmed=output_confirmed)
    return replace(breakdown, recognized=was_interpreted and breakdown.recognized)


def outcome_of(exchange: UnredactedExchange) -> Outcome:
    if exchange.ended == "unreachable":
        return "gateway_error"
    if exchange.ended == "interrupted":
        return "incomplete"
    if exchange.call.status is not None and exchange.call.status >= 400:
        return "provider_error"
    return "ok"


def _interpret_response(text: str | None, exchange: UnredactedExchange, call: Call) -> _Side:
    content_type = _header(exchange.response_headers, "content-type")
    if text is None or not _is_event_stream(content_type, text):
        return _json_or_text(text)
    try:
        assembled = protocol_of(call.agent).assemble_stream(text)
        value = redact_json(assembled.message)
        body = split_json(value)
        first_token_ms = _first_token_ms(exchange)
    except (UnknownFormat, RecursionError):
        return _plain_text(text)
    if call.outcome == "ok" and assembled.failed:
        call.outcome = "provider_error"
    elif call.outcome == "ok" and not assembled.finished:
        call.outcome = "incomplete"
    call.first_token_ms = first_token_ms
    return _Side(body, value, True, assembled.output_confirmed)


def _is_event_stream(content_type: str, text: str) -> bool:
    return content_type.startswith("text/event-stream") or text.startswith(("event:", "data:"))


def _first_token_ms(exchange: UnredactedExchange) -> int | None:
    def content_had_arrived(received_bytes: int) -> bool:
        return protocol_of(exchange.call.agent).has_content(
            _readable(exchange.response_body[:received_bytes], exchange.response_headers) or ""
        )

    first = bisect_left(
        exchange.arrivals,
        True,
        key=lambda arrival: content_had_arrived(arrival.received_bytes),
    )
    return exchange.arrivals[first].elapsed_ms if first < len(exchange.arrivals) else None


def _json_or_text(text: str | None) -> _Side:
    if not text:
        return _Side(None, None, understood=text is not None)
    try:
        value = redact_json(json.loads(text))
        return _Side(split_json(value), value, understood=True)
    except (ValueError, RecursionError):
        return _plain_text(text)


def _plain_text(text: str) -> _Side:
    redacted = redact_text(text)
    return _Side(split_text(redacted), redacted, understood=False)


def _readable(body: bytes, headers: Headers) -> str | None:
    try:
        return decompress(body, _header(headers, "content-encoding")).decode("utf-8", "replace")
    except UnreadableBody:
        return None


def _header(headers: Headers, wanted: str) -> str:
    return ",".join(value for name, value in headers if name.lower() == wanted)
