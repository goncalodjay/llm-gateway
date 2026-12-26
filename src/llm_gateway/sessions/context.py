import hashlib
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace

from llm_gateway.formats.conversation import Conversation, Message
from llm_gateway.sessions import claude_code, codex, opencode_go

_WORKING_DIRECTORY = re.compile(
    r"^[ \t]*(?:(?:- )?(?:Primary |Current )?[Ww]orking directory:[ \t]*|<cwd>\n)(\S.*)$",
    re.MULTILINE,
)


OPENCODE_SESSION = "x-opencode-session"
OPENCODE_PARENT_SESSION = "x-opencode-parent-session-id"

type ReadHeaders = Callable[[Mapping[str, str]], str | None]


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


def _declared_project(conversation: Conversation) -> str | None:
    declared = [
        *conversation.system_texts,
        *(
            text
            for item in conversation.messages
            if item.role in ("system", "developer")
            for text in item.texts
        ),
    ]
    for text in declared:
        if found := _WORKING_DIRECTORY.search(text):
            return found[1].rstrip()
    return None


def _header(name: str) -> ReadHeaders:
    return lambda headers: headers.get(name) or None


def _nothing(headers: Mapping[str, str]) -> None:
    return None


def _opencode_main_session(headers: Mapping[str, str]) -> str | None:
    return headers.get(OPENCODE_PARENT_SESSION) or headers.get(OPENCODE_SESSION)


def _opencode_subagent(headers: Mapping[str, str]) -> str | None:
    return headers.get(OPENCODE_SESSION) if headers.get(OPENCODE_PARENT_SESSION) else None


@dataclass(frozen=True)
class AgentRules:
    session: ReadHeaders = _nothing
    subagent: ReadHeaders = _nothing
    parent_subagent: ReadHeaders = _nothing
    typed_text: Callable[[Message], str] = _own_text
    is_housekeeping: Callable[[Conversation], bool] = lambda conversation: False
    project: Callable[[Conversation], str | None] = _declared_project


RULES = {
    "claude": AgentRules(
        session=_header("x-claude-code-session-id"),
        subagent=_header("x-claude-code-agent-id"),
        parent_subagent=_header("x-claude-code-parent-agent-id"),
        typed_text=claude_code.typed_text,
        is_housekeeping=claude_code.is_housekeeping,
    ),
    "codex": AgentRules(
        session=_header("session-id"),
        subagent=codex.subagent,
        parent_subagent=codex.parent_subagent,
        typed_text=codex.typed_text,
        is_housekeeping=codex.is_housekeeping,
        project=codex.project,
    ),
    "opencode": AgentRules(
        session=_opencode_main_session,
        subagent=_opencode_subagent,
        typed_text=opencode_go.typed_in_opencode,
    ),
    "hermes": AgentRules(
        session=_header(OPENCODE_SESSION), typed_text=opencode_go.typed_in_hermes
    ),
    "pi": AgentRules(session=_header(OPENCODE_SESSION), typed_text=opencode_go.typed_in_pi),
}


def context_of(
    agent: str, headers: Mapping[str, str], conversation: Conversation | None
) -> CallContext:
    rules = RULES.get(agent, AgentRules())
    context = CallContext(
        session=rules.session(headers),
        subagent=rules.subagent(headers),
        parent_subagent=rules.parent_subagent(headers),
    )
    if conversation is None:
        return context
    return replace(
        context,
        project=rules.project(conversation),
        user_message=_last_typed_message(conversation.messages, rules.typed_text),
        history=conversation.prefix_hashes,
        has_agent_tools=conversation.has_agent_tools,
        is_housekeeping=rules.is_housekeeping(conversation),
    )


def _last_typed_message(
    messages: tuple[Message, ...], typed_text: Callable[[Message], str]
) -> UserMessage | None:
    for position in reversed(range(len(messages))):
        message = messages[position]
        if message.role == "user" and (text := typed_text(message)):
            return UserMessage(text, position)
    return None
