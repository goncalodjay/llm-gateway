from llm_gateway.agents.adapter import Adapter
from llm_gateway.agents.claude_code import ClaudeCode
from llm_gateway.agents.codex import Codex
from llm_gateway.agents.hermes import Hermes
from llm_gateway.agents.opencode import OpenCode
from llm_gateway.agents.pi import Pi

ADAPTERS: dict[str, Adapter] = {
    adapter.name: adapter for adapter in (ClaudeCode(), Codex(), OpenCode(), Hermes(), Pi())
}
