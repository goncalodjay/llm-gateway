import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal

SPLIT_LISTS = ("system", "messages", "tools", "input", "output")
INLINE_LIMIT = 256

type Shape = Literal["object", "value", "text"]


@dataclass
class StoredBody:
    shape: Shape
    layout: Any
    blobs: dict[str, bytes] = field(default_factory=dict)

    def add(self, content: bytes) -> str:
        digest = hashlib.sha256(content).hexdigest()
        self.blobs[digest] = content
        return digest


def split_json(value: Any) -> StoredBody:
    if not isinstance(value, dict):
        body = StoredBody("value", None)
        body.layout = body.add(_encode(value))
        return body

    body = StoredBody("object", [])
    for key, item in value.items():
        if key in SPLIT_LISTS and isinstance(item, list):
            body.layout.append([key, "list", [body.add(_encode(element)) for element in item]])
            continue
        encoded = _encode(item)
        if len(encoded) > INLINE_LIMIT:
            body.layout.append([key, "blob", body.add(encoded)])
        else:
            body.layout.append([key, "inline", item])
    return body


def split_text(text: str) -> StoredBody:
    body = StoredBody("text", None)
    body.layout = body.add(text.encode("utf-8", "surrogatepass"))
    return body


def rebuild(shape: Shape, layout: Any, read_blob: Callable[[str], bytes]) -> Any:
    if shape == "text":
        return read_blob(layout).decode("utf-8", "surrogatepass")
    if shape == "value":
        return _decode(read_blob(layout))
    value = {}
    for key, kind, stored in layout:
        if kind == "list":
            value[key] = [_decode(read_blob(digest)) for digest in stored]
        elif kind == "blob":
            value[key] = _decode(read_blob(stored))
        else:
            value[key] = stored
    return value


def decode_blob(content: bytes) -> Any:
    try:
        return _decode(content)
    except ValueError:
        return content.decode("utf-8", "surrogatepass")


def _encode(value: Any) -> bytes:
    text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return text.encode("utf-8", "surrogatepass")


def _decode(content: bytes) -> Any:
    return json.loads(content.decode("utf-8", "surrogatepass"))
