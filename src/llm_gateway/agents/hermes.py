import json
import os
import re
from pathlib import Path

from ruamel.yaml import YAML
from ruamel.yaml.error import YAMLError
from ruamel.yaml.nodes import MappingNode, Node, ScalarNode

from llm_gateway.agents.adapter import InvalidSettings

SECTION = "model"
KEY = "base_url"
PROVIDER_KEY = "provider"
SUPPORTED_PROVIDER = "opencode-go"
_COLON = re.compile(r"[ \t]*:[ \t]*")


class Hermes:
    name = "hermes"
    title = "Hermes"
    setting = f"{SECTION}.{KEY}"
    empty_file = ""
    warning = "Si Hermes está en marcha, también como servicio, tendrás que reiniciarlo."

    def default_profile(self) -> Path:
        return Path(os.environ.get("HERMES_HOME") or Path.home() / ".hermes")

    def profiles(self) -> list[Path]:
        found = dict.fromkeys((Path.home() / ".hermes", self.default_profile()))
        return [profile for profile in found if profile.is_dir()]

    def file_of(self, profile: Path) -> Path:
        return profile / "config.yaml"

    def uses_the_setting(self, text: str) -> bool:
        return _provider(text) == SUPPORTED_PROVIDER

    def refusal(self, profile: Path, text: str, address: str) -> str | None:
        if self.uses_the_setting(text):
            return None
        chosen = _provider(text)
        return (
            f"{SECTION}.{PROVIDER_KEY} es {json.dumps(chosen, ensure_ascii=False)} y solo se admite"
            f" {SUPPORTED_PROVIDER}: elige ese proveedor con «hermes model» y repite el comando"
        )

    def read(self, text: str) -> str | None:
        place = _address_span(text)
        return None if place is None else text[slice(*place)]

    def missing_sections(self, text: str) -> int:
        return 0

    def write(self, text: str, literal: str) -> str:
        place = _address_span(text)
        if place is None:
            start, gap = _insertion_point(_model(text), text)
            return _checked(f"{text[:start]}{KEY}: {literal}{gap}{text[start:]}", literal)
        start, end = place
        was_blank, will_be_blank = start == end, not literal
        separator = " " if was_blank and not will_be_blank else ""
        kept = text[: start - 1] if will_be_blank and not was_blank else text[:start]
        return _checked(kept + separator + literal + text[end:], literal)

    def remove(self, text: str, *, created_sections: int) -> str:
        model = _model(text)
        _, end = _address_span(text)
        start = _members(model, KEY)[0][0].start_mark.index
        if model.flow_style:
            following = [key.start_mark.index for key, _ in model.value]
            end = min((index for index in following if index > end), default=end)
        else:
            start = text.rfind("\n", 0, start) + 1
            end = text.find("\n", end) + 1 or len(text)
        text = text[:start] + text[end:]
        if _address_span(text) is not None:
            raise InvalidSettings(f"tiene {self.setting} repetida")
        return text

    def literal(self, address: str) -> str:
        return json.dumps(address)

    def address(self, literal: str | None) -> object:
        try:
            return None if literal is None else YAML(typ="safe", pure=True).load(literal) or ""
        except (YAMLError, ValueError) as error:
            raise InvalidSettings(f"tiene un valor no válido en {self.setting}") from error

    def is_empty(self, text: str) -> bool:
        return not text.strip()


def _model(text: str) -> MappingNode | None:
    try:
        document = YAML(typ="safe", pure=True).compose(text)
    except (YAMLError, ValueError, RecursionError) as error:
        mark = getattr(error, "problem_mark", None)
        line = f" (línea {mark.line + 1})" if mark else ""
        raise InvalidSettings(f"no es un YAML válido{line}") from None
    model = _value(document, SECTION)
    return model if isinstance(model, MappingNode) else None


def _provider(text: str) -> str | None:
    provider = _value(_model(text), PROVIDER_KEY)
    return provider.value if isinstance(provider, ScalarNode) else None


def _value(mapping: Node | None, name: str) -> Node | None:
    found = _members(mapping, name)
    return found[0][1] if found else None


def _members(mapping: Node | None, name: str) -> list[tuple[Node, Node]]:
    if not isinstance(mapping, MappingNode):
        return []
    found = [(key, value) for key, value in mapping.value if key.value == name]
    if len(found) > 1:
        raise InvalidSettings(f"tiene {name} repetida")
    return found


def _address_span(text: str) -> tuple[int, int] | None:
    found = _members(_model(text), KEY)
    if not found:
        return None
    key, value = found[0]
    start, end = value.start_mark.index, value.end_mark.index
    if start == end:
        start = end = text.index(":", key.end_mark.index) + 1
    if not isinstance(value, ScalarNode) or not _COLON.fullmatch(text[key.end_mark.index : start]):
        raise InvalidSettings(f"define {SECTION}.{KEY} de una forma que el gateway no sabe cambiar")
    return start, end


def _insertion_point(model: MappingNode | None, text: str) -> tuple[int, str]:
    if model is None or not model.value:
        raise InvalidSettings(f"no tiene la sección {SECTION}")
    start = model.value[0][0].start_mark.index
    if model.flow_style:
        return start, ", "
    line_start = text.rfind("\n", 0, start) + 1
    line_break = "\r\n" if text[:line_start].endswith("\r\n") else "\n"
    return start, line_break + text[line_start:start]


def _checked(text: str, literal: str) -> str:
    place = _address_span(text)
    if place is None or text[slice(*place)] != literal:
        raise InvalidSettings(f"define {SECTION} de una forma que el gateway no sabe cambiar")
    return text
