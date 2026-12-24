import json
import re
from dataclasses import dataclass

_WHITESPACE = re.compile(r"[ \t\r\n]*")
_DECODER = json.JSONDecoder()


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


def read_member(text: str, section: str, key: str) -> str | None:
    inside = _section(text, section)
    member = inside and inside.last(key)
    return text[member.value_start : member.end] if member else None


def has_section(text: str, section: str) -> bool:
    return _section(text, section) is not None


def put_member(text: str, section: str, key: str, literal: str) -> str:
    inside = _section(text, section)
    if inside is None:
        return _append(text, _root(text), section, _new_object(text, key, literal))
    member = inside.last(key)
    if member is None:
        return _append(text, inside, key, literal)
    return text[: member.value_start] + literal + text[member.end :]


def remove_member(text: str, section: str, key: str, *, drop_empty_section: bool) -> str:
    inside = _section(text, section)
    member = inside and inside.last(key)
    if inside is None or member is None:
        return text
    text = _cut(text, inside, member)
    if drop_empty_section and not _section(text, section).members:
        root = _root(text)
        text = _cut(text, root, root.last(section))
    return text


def _section(text: str, section: str) -> _Object | None:
    member = _root(text).last(section)
    if member is None:
        return None
    if text[member.value_start] != "{":
        raise UnexpectedShape
    return _object(text, member.value_start)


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


def _new_object(text: str, key: str, literal: str) -> str:
    siblings = _root(text).members
    if not siblings:
        return f"{{{json.dumps(key)}: {literal}}}"
    member = f"{json.dumps(key)}{_colon(text, siblings[-1])}{literal}"
    gap = _gap_before(text, siblings[-1])
    if "\n" not in gap:
        return f"{{{member}}}"
    line_break = "\r\n" if "\r\n" in gap else "\n"
    indentation = gap[gap.rindex("\n") + 1 :]
    return f"{{{line_break}{indentation * 2}{member}{line_break}{indentation}}}"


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
