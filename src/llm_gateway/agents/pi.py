import os
from pathlib import Path

from llm_gateway.agents.json_settings import JsonSettings


class Pi(JsonSettings):
    name = "pi"
    title = "Pi"
    path = ("providers", "opencode-go", "baseUrl")
    accepts_comments = True

    def default_profile(self) -> Path:
        chosen = os.environ.get("PI_CODING_AGENT_DIR")
        return Path(chosen).expanduser() if chosen else Path.home() / ".pi" / "agent"

    def profiles(self) -> list[Path]:
        found = dict.fromkeys((Path.home() / ".pi" / "agent", self.default_profile()))
        return [profile for profile in found if profile.is_dir()]

    def file_of(self, profile: Path) -> Path:
        return profile / "models.json"
