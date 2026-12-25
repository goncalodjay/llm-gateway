import json
from pathlib import Path

from llm_gateway.agents.adapter import InvalidSettings
from llm_gateway.agents.json_text import (
    UnexpectedShape,
    missing_sections,
    put_member,
    read_member,
    remove_member,
    without_comments,
)


NOT_MODIFIED = "tiene comentarios o comas finales, así que no se modifica"


class JsonSettings:
    path: tuple[str, ...]
    accepts_comments = False
    empty_file = "{}\n"
    warning: str | None = None

    @property
    def setting(self) -> str:
        return ".".join(self.path)

    def uses_the_setting(self, text: str) -> bool:
        return True

    def refusal(self, profile: Path, text: str, address: str) -> str | None:
        if not self.accepts_comments or _is_strict_json(text):
            return None
        if self.read(text) is not None:
            return f"{NOT_MODIFIED}. Cambia a mano {self.setting} por {json.dumps(address)}"
        existing = len(self.path) - 1 - self.missing_sections(text)
        fragment = json.dumps(address)
        for name in reversed(self.path[existing:]):
            fragment = f"{{{json.dumps(name)}: {fragment}}}"
        place = ".".join(self.path[:existing]) or "las llaves principales"
        return f"{NOT_MODIFIED}. Añade esto a mano dentro de {place}:\n{fragment[1:-1]}"

    def read(self, text: str) -> str | None:
        try:
            return read_member(self._as_json(text), self.path)
        except json.JSONDecodeError as error:
            raise InvalidSettings(f"no es un JSON válido (línea {error.lineno})") from None
        except (UnexpectedShape, RecursionError, ValueError):
            raise InvalidSettings("no tiene la forma esperada") from None

    def missing_sections(self, text: str) -> int:
        return missing_sections(self._as_json(text), self.path)

    def write(self, text: str, literal: str) -> str:
        self._require_strict_json(text)
        return put_member(text, self.path, literal)

    def remove(self, text: str, *, created_sections: int) -> str:
        self._require_strict_json(text)
        return remove_member(text, self.path, created_sections=created_sections)

    def literal(self, address: str) -> str:
        return json.dumps(address)

    def address(self, literal: str | None) -> object:
        return None if literal is None else json.loads(literal)

    def is_empty(self, text: str) -> bool:
        return json.loads(text) == {}

    def _as_json(self, text: str) -> str:
        return without_comments(text) if self.accepts_comments else text

    def _require_strict_json(self, text: str) -> None:
        if not _is_strict_json(text):
            raise InvalidSettings(f"{NOT_MODIFIED}. Quita o restaura a mano {self.setting}")


def _is_strict_json(text: str) -> bool:
    try:
        json.loads(text)
    except ValueError, RecursionError:
        return False
    return True
