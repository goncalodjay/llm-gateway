from types import ModuleType

from llm_gateway.formats import anthropic, responses

_PROTOCOLS = {"claude": anthropic, "codex": responses}


def protocol_of(agent: str) -> ModuleType:
    return _PROTOCOLS[agent]
