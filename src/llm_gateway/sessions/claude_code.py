import re

from llm_gateway.formats.conversation import Conversation, Message

_NOTICE = re.compile(
    r"<(system-reminder|local-command-caveat|bash-stdout|bash-stderr)>.*?(?:</\1>|\Z)",
    re.DOTALL,
)
_COMMAND_FIELD = re.compile(
    r"<command-(name|message|args)>(.*?)(?:</command-\1>\s*|\Z)", re.DOTALL
)
_SHELL_INPUT = re.compile(r"<bash-input>(.*?)(?:</bash-input>|\Z)", re.DOTALL)
_LOCAL_OUTPUT = ("<local-command-stdout>", "<local-command-stderr>")
_INTERRUPTIONS = (
    "[Request interrupted by user]",
    "[Request interrupted by user for tool use]",
)
_SUMMARY = "This session is being continued from a previous conversation that ran out of context."
_SUMMARY_REQUEST = "CRITICAL: Respond with TEXT ONLY. Do NOT call any tools."
_SUGGESTION_REQUEST = "[SUGGESTION MODE:"
_SIDE_QUESTION = "<system-reminder>This is a side question from the user."


def typed_text(message: Message) -> str:
    typed: list[str] = []
    is_from_the_user = not message.has_tool_result
    for text in message.texts:
        text = text.strip()
        if text in _INTERRUPTIONS:
            typed = []
            is_from_the_user = True
        elif text.startswith(_LOCAL_OUTPUT):
            typed = []
        elif not text.startswith((_SUMMARY, _SUMMARY_REQUEST, _SUGGESTION_REQUEST)):
            typed.append(_without_markup(text))
    return "\n".join(filter(None, typed)) if is_from_the_user else ""


def is_housekeeping(conversation: Conversation) -> bool:
    last = next((item for item in reversed(conversation.messages) if item.role == "user"), None)
    requests = (_SUMMARY_REQUEST, _SUGGESTION_REQUEST, _SIDE_QUESTION)
    return last is not None and any(text.lstrip().startswith(requests) for text in last.texts)


def _without_markup(text: str) -> str:
    text = _NOTICE.sub("", text).strip()
    if text.startswith("<bash-input>"):
        return _SHELL_INPUT.sub(r"! \1", text).strip()
    if text.startswith("<command-"):
        command = dict(_COMMAND_FIELD.findall(text))
        invocation = f"{command.get('name', '')} {command.get('args', '')}".strip()
        return f"{invocation}\n{_COMMAND_FIELD.sub('', text)}".strip()
    return text
