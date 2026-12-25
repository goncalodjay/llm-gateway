import os
from pathlib import Path

from llm_gateway.agents.json_settings import JsonSettings


class ClaudeCode(JsonSettings):
    name = "claude"
    title = "Claude Code"
    path = ("env", "ANTHROPIC_BASE_URL")
    warning = "Mientras esté conectado, Claude Code desactiva Remote Control."

    def default_profile(self) -> Path:
        return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")

    def profiles(self) -> list[Path]:
        home = Path.home()
        found = [home / ".claude", *sorted(home.glob(".claude-*"))]
        return [profile for profile in found if self.file_of(profile).is_file()]

    def file_of(self, profile: Path) -> Path:
        return profile / "settings.json"
