import json
import os
from pathlib import Path

from llm_gateway.agents.adapter import InvalidSettings
from llm_gateway.agents.json_text import (
    UnexpectedShape,
    has_section,
    put_member,
    read_member,
    remove_member,
)

SECTION = "env"
KEY = "ANTHROPIC_BASE_URL"


class ClaudeCode:
    name = "claude"
    title = "Claude Code"
    setting = f"{SECTION}.{KEY}"
    empty_file = "{}\n"
    warning = "Mientras esté conectado, Claude Code desactiva Remote Control."

    def default_profile(self) -> Path:
        return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")

    def profiles(self) -> list[Path]:
        home = Path.home()
        found = [home / ".claude", *sorted(home.glob(".claude-*"))]
        return [profile for profile in found if self.file_of(profile).is_file()]

    def file_of(self, profile: Path) -> Path:
        return profile / "settings.json"

    def refusal(self, text: str) -> str | None:
        return None

    def read(self, text: str) -> str | None:
        try:
            return read_member(text, SECTION, KEY)
        except json.JSONDecodeError as error:
            raise InvalidSettings(f"no es un JSON válido (línea {error.lineno})") from None
        except (UnexpectedShape, RecursionError, ValueError):
            raise InvalidSettings("no tiene la forma esperada") from None

    def has_section(self, text: str) -> bool:
        return has_section(text, SECTION)

    def write(self, text: str, literal: str) -> str:
        return put_member(text, SECTION, KEY, literal)

    def remove(self, text: str, *, created_section: bool) -> str:
        return remove_member(text, SECTION, KEY, drop_empty_section=created_section)

    def literal(self, address: str) -> str:
        return json.dumps(address)

    def address(self, literal: str | None) -> object:
        return None if literal is None else json.loads(literal)

    def is_empty(self, text: str) -> bool:
        return json.loads(text) == {}
