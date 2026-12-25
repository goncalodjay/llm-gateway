from dataclasses import dataclass


@dataclass(frozen=True)
class Message:
    role: str
    texts: tuple[str, ...]
    has_tool_result: bool
    typed_texts: tuple[str, ...] | None = None


@dataclass(frozen=True)
class Conversation:
    system_texts: tuple[str, ...]
    messages: tuple[Message, ...]
    prefix_hashes: tuple[str, ...]
    has_agent_tools: bool
    purpose: str | None = None
