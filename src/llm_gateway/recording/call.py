import secrets
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Literal

from llm_gateway.formats.breakdown import Breakdown
from llm_gateway.formats.common import ResponseLink
from llm_gateway.pricing.cost import Cost

type Headers = list[tuple[str, str]]
type Kind = Literal["inference", "auxiliary"]
type Outcome = Literal["in_progress", "ok", "provider_error", "incomplete", "gateway_error"]


def now_ms() -> int:
    return time.time_ns() // 1_000_000


@dataclass
class Call:
    agent: str
    kind: Kind
    method: str
    path: str
    request_headers: Headers
    id: str = field(default_factory=lambda: secrets.token_hex(20))
    started_at: int = field(default_factory=now_ms)
    first_byte_ms: int | None = None
    first_token_ms: int | None = None
    duration_ms: int | None = None
    status: int | None = None
    outcome: Outcome = "in_progress"
    interpreted: bool | None = None
    response_headers: Headers = field(default_factory=list)
    breakdown: Breakdown | None = None
    cost: Cost | None = None
    link: ResponseLink = field(default_factory=ResponseLink)


@dataclass(frozen=True)
class Arrival:
    elapsed_ms: int
    received_bytes: int


@dataclass(frozen=True)
class UnredactedExchange:
    call: Call
    request_headers: Headers = field(repr=False)
    request_body: bytes = field(repr=False)
    response_headers: Headers = field(repr=False)
    response_body: bytes = field(repr=False)
    ended: Literal["complete", "interrupted", "unreachable"]
    arrivals: Sequence[Arrival] = ()

    @property
    def size(self) -> int:
        return len(self.request_body) + len(self.response_body)


@dataclass(frozen=True)
class Gap:
    agent: str
    reason: str
    call_id: str
    happened_at: int = field(default_factory=now_ms)
