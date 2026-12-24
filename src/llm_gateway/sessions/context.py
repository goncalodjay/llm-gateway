import hashlib
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass

from llm_gateway.formats.conversation import Conversation, Message
from llm_gateway.sessions import claude_code

_WORKING_DIRECTORY = re.compile(
    r"^[ \t]*(?:- )?(?:Primary working directory|Working directory):[ \t]*(\S.*)$",
    re.MULTILINE,
)


@dataclass(frozen=True)
class UserMessage:
    text: str
    position: int

    @property
    def text_hash(self) -> str:
        return hashlib.sha256(self.text.encode()).hexdigest()


@dataclass(frozen=True)
class CallContext:
    session: str | None = None
    subagent: str | None = None
    parent_subagent: str | None = None
    project: str | None = None
    user_message: UserMessage | None = None
    history: tuple[str, ...] = ()
    has_agent_tools: bool = False
    is_housekeeping: bool = False


def _own_text(message: Message) -> str:
    return "" if message.has_tool_result else "\n".join(message.texts).strip()


@dataclass(frozen=True)
class AgentRules:
    session_header: str | None = None
    subagent_header: str | None = None
    parent_subagent_header: str | None = None
    typed_text: Callable[[Message], str] = _own_text
    is_housekeeping: Callable[[str], bool] = lambda text: False


RULES = {
    "claude": AgentRules(
        session_header="x-claude-code-session-id",
        subagent_header="x-claude-code-agent-id",
        parent_subagent_header="x-claude-code-parent-agent-id",
        typed_text=claude_code.typed_text,
        is_housekeeping=claude_code.is_housekeeping,
    )
}


def context_of(
    agent: str, headers: Mapping[str, str], conversation: Conversation | None
) -> CallContext:
    rules = RULES.get(agent, AgentRules())

    def header(name: str | None) -> str | None:
        return headers.get(name) or None if name else None

    context = CallContext(
        session=header(rules.session_header),
        subagent=header(rules.subagent_header),
        parent_subagent=header(rules.parent_subagent_header),
    )
    if conversation is None:
        return context
    return CallContext(
        session=context.session,
        subagent=context.subagent,
        parent_subagent=context.parent_subagent,
        project=_project(conversation),
        user_message=_last_typed_message(conversation.messages, rules.typed_text),
        history=conversation.prefix_hashes,
        has_agent_tools=conversation.has_agent_tools,
        is_housekeeping=_ends_with(conversation.messages, rules.is_housekeeping),
    )


def _project(conversation: Conversation) -> str | None:
    declared = [
        *conversation.system_texts,
        *(text for item in conversation.messages if item.role == "system" for text in item.texts),
    ]
    for text in declared:
        if found := _WORKING_DIRECTORY.search(text):
            return found[1].rstrip()
    return None


def _last_typed_message(
    messages: tuple[Message, ...], typed_text: Callable[[Message], str]
) -> UserMessage | None:
    for position in reversed(range(len(messages))):
        message = messages[position]
        if message.role == "user" and (text := typed_text(message)):
            return UserMessage(text, position)
    return None


def _ends_with(messages: tuple[Message, ...], matches: Callable[[str], bool]) -> bool:
    last = next((item for item in reversed(messages) if item.role == "user"), None)
    return last is not None and any(matches(text) for text in last.texts)
