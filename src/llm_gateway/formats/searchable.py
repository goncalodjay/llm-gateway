from collections.abc import Iterator
from typing import Any

WITHOUT_READABLE_TEXT = frozenset(
    {
        "type",
        "role",
        "id",
        "tool_use_id",
        "tool_call_id",
        "finish_reason",
        "cache_control",
        "signature",
        "data",
        "media_type",
        "encrypted_content",
        "encrypted_index",
        "call_id",
        "status",
        "phase",
        "metadata",
        "internal_chat_message_metadata_passthrough",
    }
)
WRITTEN_BY_THE_MODEL = "input"
TOOL_DEFINITIONS = "additional_tools"


def readable_text(content: Any) -> str:
    text = "\n".join(_texts(content, WITHOUT_READABLE_TEXT))
    return text.encode("utf-8", "replace").decode()


def _texts(value: Any, ignored: frozenset[str]) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, list):
        for item in value:
            yield from _texts(item, ignored)
    elif isinstance(value, dict) and value.get("type") != TOOL_DEFINITIONS:
        for name, item in value.items():
            if name not in ignored:
                yield from _texts(item, frozenset() if name == WRITTEN_BY_THE_MODEL else ignored)
