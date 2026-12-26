import contextlib
import os
from pathlib import Path

from llm_gateway.agents.adapter import InvalidSettings
from llm_gateway.agents.json_settings import JsonSettings


class OpenCode(JsonSettings):
    name = "opencode"
    title = "OpenCode"
    path = ("provider", "opencode-go", "options", "baseURL")
    accepts_comments = True

    def default_profile(self) -> Path:
        if chosen := os.environ.get("OPENCODE_CONFIG_DIR"):
            return Path(chosen)
        return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "opencode"

    def profiles(self) -> list[Path]:
        profile = self.default_profile()
        return [profile] if profile.is_dir() else []

    def file_of(self, profile: Path) -> Path:
        plain, commented = _files(profile)
        if commented.is_file() and (self._defines_it(commented) or not plain.is_file()):
            return commented
        return plain

    def refusal(self, profile: Path, text: str, address: str) -> str | None:
        plain, commented = _files(profile)
        if self._defines_it(plain) and self._defines_it(commented):
            return (
                f"{self.setting} está en {plain} y en {commented}."
                " Déjala solo en uno de los dos y repite el comando"
            )
        return super().refusal(profile, text, address)

    def _defines_it(self, file: Path) -> bool:
        with contextlib.suppress(OSError, UnicodeDecodeError, InvalidSettings):
            return self.read(file.read_text(encoding="utf-8")) is not None
        return False


def _files(profile: Path) -> tuple[Path, Path]:
    return profile / "opencode.json", profile / "opencode.jsonc"
