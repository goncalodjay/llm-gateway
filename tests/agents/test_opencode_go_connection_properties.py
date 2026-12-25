import json
import tempfile
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from ruamel.yaml import YAML

from llm_gateway.agents.adapters import ADAPTERS
from llm_gateway.agents.connection import AgentConnections
from llm_gateway.config import DEFAULT_UPSTREAMS, Config, Paths

pytestmark = pytest.mark.property

names = st.text("abñ-_", min_size=1, max_size=5)
comments = st.sampled_from(["", " # nota", "   # base_url: no es esta"])
blank_lines = st.sampled_from(["", "\n", "# model:\n", "  # suelto\n"])
scalars = st.sampled_from(["1", "'it''s'", '"a: #b"', "null", "[1, {b: 2}]", "texto suelto"])
previous = st.sampled_from(
    ["", " https://a.example/v1", " 'https://a.example/v1/'", ' "http://10.0.0.1:9"', " null"]
)
line_ends = st.sampled_from(["\n", "\r\n"])


@st.composite
def hermes_files(draw):
    indentation = " " * draw(st.integers(1, 4))
    members = [f"provider:{draw(st.sampled_from([' opencode-go', ' "opencode-go"']))}"]
    if draw(st.booleans()):
        members.append(f"base_url:{draw(previous)}")
    members += [f"x{name}: {draw(scalars)}" for name in draw(st.sets(names, max_size=3))]
    if draw(st.booleans()):
        valued = [item for item in members if not item.endswith(":")]
        model = f"model: {{{', '.join(valued)}}}{draw(comments)}\n"
    else:
        ordered = draw(st.permutations(members))
        lines = [f"{indentation}{item}{draw(comments)}\n" for item in ordered]
        model = "model:\n" + "".join(draw(blank_lines) + line for line in lines)
    other_names = draw(st.sets(names, max_size=2))
    others = [f"y{name}: {draw(scalars)}{draw(comments)}\n" for name in other_names]
    text = "".join(draw(blank_lines) + part for part in draw(st.permutations([model, *others])))
    return (text if draw(st.booleans()) else text.rstrip("\n")).replace("\n", draw(line_ends))


@st.composite
def json_files(draw, path):
    addresses = st.sampled_from(["https://a.example/v1", "http://10.0.0.1:9/"])
    others = st.dictionaries(names, st.integers() | st.text(max_size=4) | st.just({}), max_size=2)
    depth = draw(st.integers(0, len(path)))
    document = draw(addresses) if depth == len(path) else draw(others)
    for name in reversed(path[:depth]):
        siblings = list((draw(others) | {name: document}).items())
        document = dict(draw(st.permutations(siblings)))
    indent = draw(st.sampled_from([None, 2, "\t"]))
    return json.dumps(document, indent=indent).replace("\n", draw(line_ends))


files = st.one_of(
    st.tuples(st.just("hermes"), hermes_files()),
    *(
        st.tuples(st.just(agent), json_files(ADAPTERS[agent].path))
        for agent in ("opencode", "pi")
    ),
)


def values_without_address(agent, text):
    path = ("model", "base_url") if agent == "hermes" else ADAPTERS[agent].path
    document = YAML(typ="safe", pure=True).load(text) if agent == "hermes" else json.loads(text)
    sections = [document]
    for name in path[:-1]:
        sections.append(sections[-1].setdefault(name, {}))
    return sections[-1].pop(path[-1], None), document


@settings(max_examples=1500, deadline=None)
@given(files)
def test_connecting_changes_only_the_address_and_disconnecting_gives_back_the_same_file(chosen):
    agent, text = chosen
    with tempfile.TemporaryDirectory() as name:
        folder = Path(name)
        file = ADAPTERS[agent].file_of(folder)
        if agent == "opencode":
            file = folder / "opencode.json"
        file.write_bytes(text.encode())
        paths = Paths(folder / "config", folder / "data", folder / "state")
        connections = AgentConnections(paths, Config(8377, DEFAULT_UPSTREAMS))
        connections.connect(connections.plan(agent, folder))
        address, others = values_without_address(agent, file.read_bytes().decode())
        assert address == f"http://127.0.0.1:8377/{agent}"
        assert others == values_without_address(agent, text)[1]

        connections.disconnect(connections.find(agent, folder))
        assert file.read_bytes() == text.encode()
