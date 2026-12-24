import re
from collections.abc import Iterator

_LINE_END = re.compile(r"\r\n|\r|\n")


def complete_event_data(stream: str) -> Iterator[str]:
    data: list[str] = []
    for line in _LINE_END.split(stream.removeprefix("\ufeff"))[:-1]:
        if line == "":
            if data:
                yield "\n".join(data)
            data = []
        elif line.startswith("data:"):
            data.append(line[5:].removeprefix(" "))
