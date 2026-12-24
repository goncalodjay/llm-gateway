from dataclasses import dataclass, field
from typing import Any

PART_NAMES = ("system", "messages", "tools", "response", "thinking", "params")

type Parts = dict[str, Any]


@dataclass(frozen=True)
class Tokens:
    input_tokens: int | None = None
    cache_read_tokens: int | None = None
    cache_write_5m_tokens: int | None = None
    cache_write_1h_tokens: int | None = None
    output_tokens: int | None = None
    thinking_tokens: int | None = None

    @property
    def input_total(self) -> int | None:
        if self.input_tokens is None:
            return None
        cached = (self.cache_read_tokens, self.cache_write_5m_tokens, self.cache_write_1h_tokens)
        return self.input_tokens + sum(count or 0 for count in cached)


@dataclass(frozen=True)
class ToolUse:
    name: str | None
    id: str | None


@dataclass(frozen=True)
class Breakdown:
    recognized: bool
    requested_model: str | None = None
    response_model: str | None = None
    stop_reason: str | None = None
    tokens: Tokens = field(default_factory=Tokens)
    web_search_requests: int | None = None
    speed: str | None = None
    inference_geo: str | None = None
    tool_uses: tuple[ToolUse, ...] = ()
