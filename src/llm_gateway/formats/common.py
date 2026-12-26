from dataclasses import dataclass
from typing import Any

LARGEST_STORABLE_COUNT = 2**63 - 1
MALFORMED_EVENT_ERRORS = (ValueError, KeyError, TypeError, AttributeError)
SPEEDS = {"auto": "standard", "default": "standard", "priority": "fast"}


class UnknownFormat(Exception):
    pass


@dataclass
class AssembledMessage:
    message: dict[str, Any]
    finished: bool
    failed: bool
    output_confirmed: bool


@dataclass(frozen=True)
class ResponseLink:
    response_id: str | None = None
    previous_response_id: str | None = None


def as_object(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def type_of(block: Any) -> Any:
    return block.get("type") if isinstance(block, dict) else None


def count_in(values: dict[str, Any], name: str) -> int | None:
    value = values.get(name)
    return value if type(value) is int and 0 <= value <= LARGEST_STORABLE_COUNT else None


def listed(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def as_text(value: Any) -> str | None:
    return value.encode("utf-8", "replace").decode() if isinstance(value, str) else None
