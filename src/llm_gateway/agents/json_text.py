import json
import re
from dataclasses import dataclass

_WHITESPACE = re.compile(r"[ \t\r\n]*")
_DECODER = json.JSONDecoder()
_COMMENT = re.compile(r'(?P<string>"(?:[^"\\]|\\.)*")|//[^\n]*|/\*.*?\*/', re.DOTALL)
_TRAILING_COMMA = re.compile(r'(?P<string>"(?:[^"\\]|\\.)*")|,(?=\s*[}\]])', re.DOTALL)

type Path = tuple[str, ...]


class UnexpectedShape(Exception):
    pass


@dataclass(frozen=True)
class _Member:
    key: str
    start: int
    key_end: int
    value_start: int
    end: int


@dataclass(frozen=True)
class _Object:
    start: int
    members: tuple[_Member, ...]

    def last(self, key: str) -> _Member | None:
        return next((member for member in reversed(self.members) if member.key == key), None)


def read_member(text: str, path: Path) -> str | None:
    inside, missing = _deepest(text, path[:-1])
    member = None if missing else inside.last(path[-1])
    return text[member.value_start : member.end] if member else None


def missing_sections(text: str, path: Path) -> int:
    return len(_deepest(text, path[:-1])[1])


def put_member(text: str, path: Path, literal: str) -> str:
    inside, missing = _deepest(text, path[:-1])
    if not missing and (member := inside.last(path[-1])):
        return text[: member.value_start] + literal + text[member.end :]
    name, *inner = (*missing, path[-1])
    depth = len(path) - len(inner)
    return _append(text, inside, name, _nested(text, inner, literal, depth))


def remove_member(text: str, path: Path, *, created_sections: int) -> str:
    text = _remove(text, path)
    innermost_first = [path[:length] for length in range(len(path) - 1, 0, -1)]
    for section in innermost_first[:created_sections]:
        if _deepest(text, section)[0].members:
            break
        text = _remove(text, section)
    return text


def _remove(text: str, path: Path) -> str:
    inside, missing = _deepest(text, path[:-1])
    member = None if missing else inside.last(path[-1])
    return text if member is None else _cut(text, inside, member)


def _deepest(text: str, sections: Path) -> tuple[_Object, Path]:
    inside = _root(text)
    for level, name in enumerate(sections):
        member = inside.last(name)
        if member is None:
            return inside, sections[level:]
        if text[member.value_start] != "{":
            raise UnexpectedShape
        inside = _object(text, member.value_start)
    return inside, ()


def without_comments(text: str) -> str:
    for pattern in (_COMMENT, _TRAILING_COMMA):
        text = pattern.sub(lambda found: found["string"] or _blank(found[0]), text)
    return text


def _blank(text: str) -> str:
    return re.sub(r"[^\r\n]", " ", text)


def _root(text: str) -> _Object:
    json.loads(text)
    start = _skip(text, 0)
    if text[start] != "{":
        raise UnexpectedShape
    return _object(text, start)


def _object(text: str, start: int) -> _Object:
    members = []
    position = _skip(text, start + 1)
    while text[position] != "}":
        if text[position] == ",":
            position = _skip(text, position + 1)
        key, key_end = _DECODER.raw_decode(text, position)
        value_start = _skip(text, _skip(text, key_end) + 1)
        _, end = _DECODER.raw_decode(text, value_start)
        members.append(_Member(key, position, key_end, value_start, end))
        position = _skip(text, end)
    return _Object(start, tuple(members))


def _skip(text: str, position: int) -> int:
    return _WHITESPACE.match(text, position).end()


def _append(text: str, target: _Object, key: str, literal: str) -> str:
    if not target.members:
        position = target.start + 1
        return f"{text[:position]}{json.dumps(key)}: {literal}{text[position:]}"
    last = target.members[-1]
    member = f"{_gap_before(text, last)}{json.dumps(key)}{_colon(text, last)}{literal}"
    return f"{text[: last.end]},{member}{text[last.end :]}"


def _nested(text: str, names: list[str], literal: str, depth: int) -> str:
    if not names:
        return literal
    name, *inner = names
    siblings = _root(text).members
    gap = _gap_before(text, siblings[-1]) if siblings else ""
    colon = _colon(text, siblings[-1]) if siblings else ": "
    member = f"{json.dumps(name)}{colon}{_nested(text, inner, literal, depth + 1)}"
    if "\n" not in gap:
        return f"{{{member}}}"
    line_break = "\r\n" if "\r\n" in gap else "\n"
    indentation = gap[gap.rindex("\n") + 1 :]
    return (
        f"{{{line_break}{indentation * (depth + 1)}{member}{line_break}{indentation * depth}}}"
    )


def _gap_before(text: str, member: _Member) -> str:
    before = text[: member.start]
    return before[len(before.rstrip(" \t\r\n")) :]


def _colon(text: str, member: _Member) -> str:
    return text[member.key_end : member.value_start]


def _cut(text: str, target: _Object, member: _Member) -> str:
    index = target.members.index(member)
    if index + 1 < len(target.members):
        return text[: member.start] + text[target.members[index + 1].start :]
    start = target.members[index - 1].end if index else target.start + 1
    return text[:start] + text[member.end :]
