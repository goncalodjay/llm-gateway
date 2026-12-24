import json
import tempfile
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from llm_gateway.agents.connection import AgentConnections
from llm_gateway.config import Config, Paths

pytestmark = pytest.mark.property

KEY = "ANTHROPIC_BASE_URL"
GATEWAY = "http://127.0.0.1:8377/claude"

names = st.sampled_from(["env", KEY, "theme", "ñ", 'a"b', "", "{", "\\"]) | st.text(max_size=5)
values = st.recursive(
    st.none() | st.booleans() | st.integers() | st.floats(allow_nan=False) | st.text(max_size=8),
    lambda inner: st.lists(inner, max_size=3) | st.dictionaries(names, inner, max_size=3),
    max_leaves=8,
)
addresses = st.sampled_from(["https://previa.example", "http://10.0.0.1:9/base/", ""])
sections = st.builds(
    lambda others, own: {k: v for k, v in others.items() if k != KEY} | own,
    st.dictionaries(names, st.text(max_size=5), max_size=3),
    st.just({}) | st.fixed_dictionaries({KEY: addresses}),
)
documents = st.builds(
    lambda others, own, env_first: (
        own | {k: v for k, v in others.items() if k != "env"}
        if env_first
        else {k: v for k, v in others.items() if k != "env"} | own
    ),
    st.dictionaries(names, values, max_size=4),
    st.just({}) | st.fixed_dictionaries({"env": sections}),
    st.booleans(),
)
layouts = st.fixed_dictionaries(
    {
        "indent": st.sampled_from([None, 0, 2, "\t"]),
        "separators": st.sampled_from([(",", ":"), (", ", ": "), (" ,", " : ")]),
        "ensure_ascii": st.booleans(),
    }
)
margins = st.sampled_from(["", "\n", " \r\n\t"])


def a_connected_profile(folder, text):
    paths = Paths(folder / "config", folder / "data", folder / "state")
    connections = AgentConnections(
        paths, Config(8377, {"claude": "https://api.anthropic.com"})
    )
    file = folder / "settings.json"
    file.write_bytes(text.encode())
    connections.connect(connections.plan("claude", folder))
    return connections, file


@settings(max_examples=1000, deadline=None)
@given(documents, layouts, margins)
def test_connecting_and_disconnecting_gives_back_the_same_file(document, layout, margin):
    text = margin + json.dumps(document, **layout) + margin
    with tempfile.TemporaryDirectory() as folder:
        connections, file = a_connected_profile(Path(folder), text)
        connected = json.loads(file.read_bytes())
        assert connected["env"].pop(KEY) == GATEWAY
        before = json.loads(text)
        before.setdefault("env", {}).pop(KEY, None)
        assert connected == before

        connections.disconnect(connections.find("claude", Path(folder)))
        assert file.read_bytes() == text.encode()


@settings(max_examples=1000, deadline=None)
@given(documents, documents, st.none() | addresses, st.booleans(), layouts)
def test_disconnecting_never_changes_what_the_user_edited(
    original, edited, address, first, layout
):
    with tempfile.TemporaryDirectory() as folder:
        connections, file = a_connected_profile(Path(folder), json.dumps(original))
        after = json.loads(json.dumps(edited))
        chosen = GATEWAY if address is None else address
        others = {k: v for k, v in after.pop("env", {}).items() if k != KEY}
        env = {KEY: chosen} | others if first else others | {KEY: chosen}
        after = {"env": env} | after if first else after | {"env": env}
        text = json.dumps(after, **layout)
        file.write_bytes(text.encode())

        connections.disconnect(connections.find("claude", Path(folder)))
        if address is not None:
            assert file.read_bytes() == text.encode()
            return
        kept = json.loads(file.read_bytes())
        previous = original.get("env", {}).get(KEY)
        assert kept.get("env", {}).get(KEY) == previous
        after["env"].pop(KEY)
        kept.get("env", {}).pop(KEY, None)
        assert (kept | {"env": kept.get("env", {})}) == after
