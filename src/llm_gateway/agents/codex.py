import json
import os
from pathlib import Path

import tomlkit
from tomlkit.exceptions import TOMLKitError

from llm_gateway.agents.adapter import InvalidSettings

KEY = "openai_base_url"
PROVIDER_KEY = "model_provider"
SUPPORTED_PROVIDER = "openai"


class Codex:
    name = "codex"
    title = "Codex"
    setting = KEY
    empty_file = ""
    warning = None

    def default_profile(self) -> Path:
        return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")

    def profiles(self) -> list[Path]:
        found = dict.fromkeys((Path.home() / ".codex", self.default_profile()))
        return [profile for profile in found if self.file_of(profile).is_file()]

    def file_of(self, profile: Path) -> Path:
        return profile / "config.toml"

    def uses_the_setting(self, text: str) -> bool:
        return _parse(text).get(PROVIDER_KEY, SUPPORTED_PROVIDER) == SUPPORTED_PROVIDER

    def refusal(self, profile: Path, text: str, address: str) -> str | None:
        if self.uses_the_setting(text):
            return None
        provider = _parse(text)[PROVIDER_KEY]
        return (
            f"{PROVIDER_KEY} es {json.dumps(provider, default=str, ensure_ascii=False)}, y ese"
            f" proveedor no usa {KEY}: sus llamadas no pasarían por el gateway"
        )

    def read(self, text: str) -> str | None:
        item = _parse(text).get(KEY)
        if isinstance(item, dict):
            raise InvalidSettings(f"define {KEY} como una tabla y debe ser un texto")
        return None if item is None else item.as_string()

    def missing_sections(self, text: str) -> int:
        return 0

    def write(self, text: str, literal: str) -> str:
        document = _parse(text)
        if KEY not in document:
            first_line, _, _ = text.partition("\n")
            line_end = "\r\n" if first_line.endswith("\r") else "\n"
            return f"{KEY} = {literal}{line_end}{text}"
        document[KEY] = tomlkit.value(literal)
        return document.as_string()

    def remove(self, text: str, *, created_sections: int) -> str:
        document = _parse(text)
        first_line, _, others = text.partition("\n")
        if first_line.removesuffix("\r") == f"{KEY} = {document[KEY].as_string()}":
            return others
        document.remove(KEY)
        return document.as_string()

    def literal(self, address: str) -> str:
        return json.dumps(address)

    def address(self, literal: str | None) -> object:
        return None if literal is None else tomlkit.value(literal).unwrap()

    def is_empty(self, text: str) -> bool:
        return not text.strip()


def _parse(text: str) -> tomlkit.TOMLDocument:
    try:
        return tomlkit.parse(text)
    except (TOMLKitError, ValueError, RecursionError) as error:
        line = getattr(error, "line", None)
        raise InvalidSettings(
            "no es un TOML válido" + (f" (línea {line})" if line else "")
        ) from None
