from llm_gateway.agents.adapter import Adapter
from llm_gateway.agents.claude_code import ClaudeCode
from llm_gateway.agents.codex import Codex

ADAPTERS: dict[str, Adapter] = {adapter.name: adapter for adapter in (ClaudeCode(), Codex())}
