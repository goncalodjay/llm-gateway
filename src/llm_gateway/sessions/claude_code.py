import re

_AUTOMATIC = re.compile(
    r"<(system-reminder|local-command-caveat|local-command-stdout|local-command-stderr)>"
    r".*?(?:</\1>|\Z)",
    re.DOTALL,
)
_COMMAND_FIELD = re.compile(r"<command-(name|message|args)>(.*?)</command-\1>\s*", re.DOTALL)
_INTERRUPTED = re.compile(r"\[Request interrupted by user(?: for tool use)?\]")
_SUMMARY_REQUEST = "CRITICAL: Respond with TEXT ONLY. Do NOT call any tools."
_SUMMARY = "This session is being continued from a previous conversation that ran out of context."


def typed_text(text: str) -> str:
    if text.lstrip().startswith((_SUMMARY_REQUEST, _SUMMARY)):
        return ""
    ran_locally = "<local-command-" in text
    text = _INTERRUPTED.sub("", _AUTOMATIC.sub("", text))
    command = dict(_COMMAND_FIELD.findall(text))
    text = _COMMAND_FIELD.sub("", text).strip()
    if command.get("name") and not ran_locally:
        invocation = f"{command['name']} {command.get('args', '')}".strip()
        text = f"{invocation}\n{text}".strip()
    return text


def asks_for_a_summary(text: str) -> bool:
    return text.lstrip().startswith(_SUMMARY_REQUEST)
