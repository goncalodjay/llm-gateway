import re

from llm_gateway.formats.conversation import Message

_OPENCODE_NOTICE = re.compile(r"<(system-reminder)>.*?(?:</\1>|\Z)", re.DOTALL)
_OPENCODE_OWN_TEXTS = (
    "Called the Read tool with the following input:",
    "Called the list tool with the following input:",
    "Reading MCP resource: ",
    "<path>",
    "What did we do so far?",
    "Continue if you have next steps, or stop and ask for clarification",
    "Summarize the task tool output above and continue with your task.",
    "The following tool was executed by the user",
)
_HERMES_MEMORY = re.compile(r"<(memory-context)>.*?(?:</\1>|\Z)", re.DOTALL)
_HERMES_SUMMARIES = ("[CONTEXT COMPACTION", "[CONTEXT SUMMARY]:")
_PI_FILE = re.compile(r"<(file) name=\"[^\"\n]*\">.*?(?:</\1>\n?|\Z)", re.DOTALL)
_PI_SKILL = re.compile(r"<(skill) name=\"([^\"\n]*)\"[^>\n]*>.*?(?:</\1>|\Z)", re.DOTALL)
_PI_SUMMARIES = (
    "The conversation history before this point was compacted into the following summary:",
    "The following is a summary of a branch that this conversation came back from:",
)


def typed_in_opencode(message: Message) -> str:
    return _typed(message, _OPENCODE_OWN_TEXTS, lambda text: _OPENCODE_NOTICE.sub("", text))


def typed_in_hermes(message: Message) -> str:
    return _typed(message, _HERMES_SUMMARIES, lambda text: _HERMES_MEMORY.sub("", text))


def typed_in_pi(message: Message) -> str:
    return _typed(
        message,
        _PI_SUMMARIES,
        lambda text: _PI_SKILL.sub(r"/skill:\2", _PI_FILE.sub("", text)),
    )


def _typed(message: Message, own_texts: tuple[str, ...], without_additions) -> str:
    if message.has_tool_result:
        return ""
    typed = (
        without_additions(text).strip()
        for text in message.texts
        if not text.lstrip().startswith(own_texts)
    )
    return "\n".join(filter(None, typed))
