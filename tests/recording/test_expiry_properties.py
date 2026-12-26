import json
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from llm_gateway.recording.cleanup import ContentCleanup
from llm_gateway.storage.database import Database
from llm_gateway.storage.reading import Interval, ReadingDatabase
from llm_gateway.storage.search import BEFORE_ANY_MATCH
from tests.support.api import noon, save_call
from tests.support.cleanup import clean

pytestmark = pytest.mark.property

WORDS = ["zafiro", "topacio", "esmeralda", "turquesa", "amatista", "granate"]
ALWAYS = Interval(0, 2**62)
MOST_STEPS = 500

texts = st.sampled_from(WORDS)
calls = st.fixed_dictionaries(
    {
        "days_ago": st.sampled_from([0, 1, 58, 59, 61, 62, 90, 400]),
        "session": st.sampled_from(["a", "b", None]),
        "outcome": st.sampled_from(["ok", "ok", "ok", "provider_error", "in_progress"]),
        "system": st.none() | texts,
        "messages": st.lists(texts, max_size=4),
        "answer": st.none() | texts,
        "turn": st.sampled_from(["primera", "segunda"]),
    }
)
cleanup_steps = st.integers(1, 6)
histories = st.tuples(
    st.lists(calls, min_size=1, max_size=25), st.lists(calls | cleanup_steps, max_size=12)
)


class Recorded:
    def __init__(self, file: Path) -> None:
        self.file = file
        self.sent = {}
        self.count = 0

    def add(self, database, call):
        self.count += 1
        request = {"messages": [{"role": "user", "content": text} for text in call["messages"]]}
        if call["system"] is not None:
            request["system"] = call["system"]
        response = None if call["answer"] is None else {"content": [call["answer"]]}
        call_id = save_call(
            database,
            noon(call["days_ago"]) + self.count,
            self.count,
            session=call["session"],
            outcome=call["outcome"],
            request=request,
            response=response,
            text=call["turn"],
        )
        database.index_call(call_id)
        words = {*call["messages"], call["system"], call["answer"]} - {None}
        is_live = call["days_ago"] < 60 or call["outcome"] == "in_progress"
        self.sent[call_id] = (is_live, request, response, words)

    def totals(self):
        with closing(ReadingDatabase(self.file)) as database:
            rows = database._rows(
                "SELECT session_id, count(*), sum(cost_picousd), sum(input_tokens),"
                " sum(output_tokens) FROM calls GROUP BY session_id ORDER BY session_id",
                (),
            )
            return database.usage_by_agent(ALWAYS), rows


@settings(max_examples=250, deadline=None)
@given(histories)
def test_the_cleanup_only_deletes_what_no_live_call_uses(history):
    before, meanwhile = history
    with TemporaryDirectory() as name:
        folder = Path(name)
        recorded = Recorded(folder / "gateway.db")
        with closing(Database(recorded.file)) as database:
            for call in before:
                recorded.add(database, call)
            recorded.add(database, before[0] | {"days_ago": 0, "outcome": "ok"})
            recorded_before_cleaning = set(recorded.sent)
            cleanup = ContentCleanup(folder / "config.toml", first_after=0)
            for event in meanwhile:
                if isinstance(event, dict):
                    recorded.add(database, event)
                    continue
                for _ in range(event):
                    if cleanup.seconds_until_due() == 0:
                        cleanup.advance(database)
        with closing(Database(recorded.file)) as database:
            assert clean(database, steps=MOST_STEPS) < MOST_STEPS
            for call_id, (is_live, request, response, _) in recorded.sent.items():
                kept = (request, response) if is_live else (None, None)
                assert (
                    database.read_body(call_id, "request"),
                    database.read_body(call_id, "response"),
                ) == kept
            for text, call_ids in database._connection.execute(
                "SELECT user_text, json_group_array(calls.id) FROM turns JOIN calls"
                " ON turn_id = turns.id GROUP BY turns.id"
            ):
                live = {call_id for call_id in json.loads(call_ids) if recorded.sent[call_id][0]}
                assert live or text is None
                assert text is not None or live.isdisjoint(recorded_before_cleaning)
        live_words = set().union(*(words for live, *_, words in recorded.sent.values() if live))
        with closing(ReadingDatabase(recorded.file)) as reading:
            for word in WORDS:
                found = reading.find_text(
                    word, agent=None, after=BEFORE_ANY_MATCH, excluded_calls=[], limit=100
                )
                assert bool(found) == (word in live_words)
                for match in found:
                    is_live, _, _, words = recorded.sent[match.call_id]
                    assert is_live and word in words
        written = b"".join(file.read_bytes() for file in folder.glob("gateway.db*")).lower()
        for word in set(WORDS) - live_words:
            assert word.encode() not in written


@settings(max_examples=150, deadline=None)
@given(st.lists(calls, min_size=1, max_size=25))
def test_the_cleanup_never_changes_a_total(before):
    with TemporaryDirectory() as name:
        folder = Path(name)
        recorded = Recorded(folder / "gateway.db")
        with closing(Database(recorded.file)) as database:
            for call in [*before, before[0] | {"days_ago": 0}]:
                recorded.add(database, call)
            totals = recorded.totals()
            for _ in range(2):
                assert clean(database, steps=MOST_STEPS) < MOST_STEPS
                assert recorded.totals() == totals
