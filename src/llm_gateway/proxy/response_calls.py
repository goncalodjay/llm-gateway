import json
import logging
import time
from collections import deque
from dataclasses import dataclass, field
from http import HTTPStatus
from typing import Any, Literal

from llm_gateway.formats.responses import FINAL_EVENTS
from llm_gateway.recording.call import Arrival, Call, Headers, UnredactedExchange, now_ms
from llm_gateway.recording.recorder import Recorder
from llm_gateway.recording.secrets import redact_headers

type Sender = Literal["agent", "provider"]

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class _Note:
    sender: Sender
    message: bytes
    at: float = field(default_factory=time.monotonic)
    at_ms: int = field(default_factory=now_ms)


@dataclass
class _OpenCall:
    call: Call
    request: bytes
    lane: str | None
    started: float
    response_id: str | None = None
    received: bytearray = field(default_factory=bytearray)
    arrivals: list[Arrival] = field(default_factory=list)

    def receive(self, note: _Note) -> None:
        for line in note.message.splitlines():
            self.received += b"data: " + line + b"\n"
        self.received += b"\n"
        self.arrivals.append(Arrival(self.elapsed_ms(note.at), len(self.received)))

    def elapsed_ms(self, at: float) -> int:
        return round((at - self.started) * 1000)


class ResponseCalls:
    def __init__(
        self,
        recorder: Recorder,
        agent: str,
        path: str,
        request_headers: Headers,
        response_headers: Headers,
    ) -> None:
        self._recorder = recorder
        self._agent = agent
        self._path = path
        self._request_headers = request_headers
        self._response_headers = [
            (name, value)
            for name, value in response_headers
            if not name.lower().startswith("content-")
        ]
        self._notes: deque[_Note] = deque()
        self._open: list[_OpenCall] = []
        self._ended_responses: set[str] = set()

    def note(self, sender: Sender, message: bytes) -> None:
        self._notes.append(_Note(sender, message))

    def record_noted(self) -> None:
        while self._notes:
            note = self._notes.popleft()
            try:
                self._record(note)
            except Exception as error:
                log.error("No se pudo registrar un mensaje: %s", type(error).__name__)

    def finish(self) -> None:
        self.record_noted()
        for unfinished in list(self._open):
            self._end(unfinished, time.monotonic(), "interrupted")

    def _record(self, note: _Note) -> None:
        try:
            message = json.loads(note.message)
        except (ValueError, RecursionError):
            return
        if not isinstance(message, dict):
            return
        if note.sender == "agent":
            if message.get("type") == "response.create":
                self._start(note, message)
        elif (receiver := self._receiver_of(message)) is not None:
            receiver.receive(note)
            if message.get("type") in FINAL_EVENTS:
                self._take_status(receiver.call, message)
                self._end(receiver, note.at, "complete")

    def _start(self, note: _Note, message: dict[str, Any]) -> None:
        call = Call(
            agent=self._agent,
            kind="auxiliary" if message.get("generate") is False else "inference",
            method="GET",
            path=self._path,
            request_headers=redact_headers(self._request_headers),
            started_at=note.at_ms,
            status=HTTPStatus.SWITCHING_PROTOCOLS,
        )
        lane = message.get("stream_id")
        self._open.append(_OpenCall(call, bytes(note.message), lane, note.at))
        self._recorder.call_started(call)

    def _receiver_of(self, message: dict[str, Any]) -> _OpenCall | None:
        response = message.get("response")
        response_id = response.get("id") if isinstance(response, dict) else None
        response_id = response_id or message.get("response_id")
        if not isinstance(response_id, str):
            response_id = None
        if response_id is not None:
            for candidate in self._open:
                if candidate.response_id == response_id:
                    return candidate
        if response_id in self._ended_responses:
            return None
        waiting = [item for item in self._open if item.lane == message.get("stream_id")]
        if response_id is not None:
            waiting = [item for item in waiting if item.response_id is None]
        if not waiting and message.get("type") == "error" and len(self._open) == 1:
            waiting = self._open
        if not waiting:
            return None
        if response_id is not None:
            waiting[0].response_id = response_id
        return waiting[0]

    def _take_status(self, call: Call, message: dict[str, Any]) -> None:
        status = message.get("status")
        if type(status) is int and 400 <= status <= 599:
            call.status = status

    def _end(self, ended: _OpenCall, at: float, how: Literal["complete", "interrupted"]) -> None:
        self._open.remove(ended)
        if ended.response_id is not None:
            self._ended_responses.add(ended.response_id)
        ended.call.duration_ms = ended.elapsed_ms(at)
        if ended.arrivals:
            ended.call.first_byte_ms = ended.arrivals[0].elapsed_ms
        self._recorder.call_ended(
            UnredactedExchange(
                call=ended.call,
                request_headers=self._request_headers,
                request_body=ended.request,
                response_headers=self._response_headers,
                response_body=bytes(ended.received),
                ended=how,
                arrivals=ended.arrivals,
            )
        )
