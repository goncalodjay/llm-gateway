import tempfile
from contextlib import closing
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from llm_gateway.formats.anthropic import read_conversation
from llm_gateway.formats.breakdown import Breakdown
from llm_gateway.recording.call import Call
from llm_gateway.sessions.context import context_of
from llm_gateway.storage.database import Database
from tests.support.conversation import TOOLS, assistant, used_tool, user

pytestmark = pytest.mark.property

SUGGESTION = "[SUGGESTION MODE: Suggest what comes next.]"

messages = st.lists(
    st.sampled_from(
        [[user("hola")], [user("continúa")], [assistant("Voy")], used_tool(1), [user(SUGGESTION)]]
    ),
    max_size=4,
).map(lambda steps: [message for step in steps for message in step])
calls = st.lists(
    st.fixed_dictionaries(
        {
            "agent": st.sampled_from(["claude", "claude", "claude", "otro"]),
            "kind": st.sampled_from(["inference", "inference", "inference", "auxiliary"]),
            "session": st.sampled_from(["s1", "s2", None]),
            "subagent": st.sampled_from([None, None, "a1", "a2"]),
            "tools": st.sampled_from([TOOLS, TOOLS, []]),
            "messages": messages,
            "started_at": st.integers(1, 40),
            "duration_ms": st.integers(0, 20),
            "stop": st.sampled_from(["tool_use", "end_turn", None]),
        }
    ),
    min_size=1,
    max_size=12,
)


def group_in_order_of_arrival(numbered_calls):
    with tempfile.TemporaryDirectory() as directory:
        with closing(Database(Path(directory) / "gateway.db")) as database:
            for number, sent in numbered_calls:
                call = Call(sent["agent"], sent["kind"], "POST", "/v1/messages", [])
                call.id = f"{number:040x}"
                call.started_at = sent["started_at"]
                call.duration_ms = sent["duration_ms"]
                call.outcome = "ok"
                call.breakdown = Breakdown(recognized=True, stop_reason=sent["stop"])
                database.save_finished(call, {})
                names = {
                    "x-claude-code-session-id": sent["session"],
                    "x-claude-code-agent-id": sent["subagent"],
                }
                headers = {name: value for name, value in names.items() if value is not None}
                body = {"messages": sent["messages"], "tools": sent["tools"]}
                context = context_of(sent["agent"], headers, read_conversation(body))
                database.save_group(call.id, context)
            return {
                table: {row["id"]: row for row in database.find(table, "")}
                for table in ("sessions", "turns", "calls")
            }


@settings(max_examples=1000, deadline=None)
@given(calls)
def test_a_call_belongs_to_at_most_one_turn_and_it_is_of_its_own_session(sent):
    saved = group_in_order_of_arrival(enumerate(sent))
    for number, call in enumerate(sent):
        row = saved["calls"][f"{number:040x}"]
        assert row["grouping_pending"] == 0
        belongs_to_a_turn = call["kind"] == "inference" and row["session_id"] is not None
        assert (row["turn_id"] is not None) == belongs_to_a_turn
        if belongs_to_a_turn:
            assert saved["turns"][row["turn_id"]]["session_id"] == row["session_id"]
    for turn in saved["turns"].values():
        own = [row for row in saved["calls"].values() if row["turn_id"] == turn["id"]]
        assert turn["started_at"] == min(row["started_at"] for row in own)
        assert turn["ended_at"] == max(row["started_at"] + row["duration_ms"] for row in own)


@settings(max_examples=600, deadline=None)
@given(calls)
def test_sessions_with_different_identifiers_never_share_calls_nor_affect_each_other(sent):
    def is_of(call, name):
        return call["agent"] == "claude" and call["session"] == name

    def grouped(numbered_calls, name):
        numbered_calls = list(numbered_calls)
        saved = group_in_order_of_arrival(numbered_calls)
        rows = {
            number: saved["calls"][f"{number:040x}"]
            for number, call in numbered_calls
            if is_of(call, name)
        }
        owners = {row["session_id"] for row in rows.values()}
        assert len(owners) == bool(rows)
        held = [row for row in saved["calls"].values() if row["session_id"] in owners]
        assert len(held) == len(rows)
        return {
            number: (
                row["thread"],
                {other for other in rows if rows[other]["turn_id"] == row["turn_id"]},
            )
            for number, row in rows.items()
        }

    numbered = list(enumerate(sent))
    for name in ("s1", "s2"):
        alone = [(number, call) for number, call in numbered if is_of(call, name)]
        assert grouped(numbered, name) == grouped(alone, name)
