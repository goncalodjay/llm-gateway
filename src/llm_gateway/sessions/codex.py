import re
from collections.abc import Mapping
from html import unescape

from llm_gateway.formats.conversation import Conversation, Message

_ENVIRONMENT = "<environment_context>"
_WORKING_DIRECTORY = re.compile(r"<cwd>([^<]+)</cwd>")
_WRAPPED = re.compile(r"<([a-z_]+)>")
_PROJECT_INSTRUCTIONS = "# AGENTS.md instructions"
_ORDINARY_REQUEST = "turn"


def typed_text(message: Message) -> str:
    texts = message.typed_texts
    if texts is None:
        texts = tuple(text for text in message.texts if not _added_by_codex(text.strip()))
    return "\n".join(texts).strip()


def is_housekeeping(conversation: Conversation) -> bool:
    return conversation.purpose not in (None, _ORDINARY_REQUEST)


def project(conversation: Conversation) -> str | None:
    for message in conversation.messages:
        for text in message.texts:
            if not text.lstrip().startswith(_ENVIRONMENT):
                continue
            if found := _WORKING_DIRECTORY.search(text):
                return unescape(found[1]).strip()
    return None


def subagent(headers: Mapping[str, str]) -> str | None:
    return _other_than_the_session(headers, "thread-id")


def parent_subagent(headers: Mapping[str, str]) -> str | None:
    return _other_than_the_session(headers, "x-codex-parent-thread-id")


def _other_than_the_session(headers: Mapping[str, str], name: str) -> str | None:
    thread = headers.get(name) or None
    return None if thread == headers.get("session-id") else thread


def _added_by_codex(text: str) -> bool:
    if text.startswith(_PROJECT_INSTRUCTIONS):
        return True
    opening = _WRAPPED.match(text)
    return opening is not None and text.endswith(f"</{opening[1]}>")
