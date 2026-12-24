from contextlib import closing

from tests.support.conversation import Talk, assistant, outline, user
from tests.support.messages import TEXT, a_message
from tests.support.previous_version import add_call, create_first_version

HOUR = 3_600_000
START = 1_790_000_000_000


async def test_previous_calls_are_grouped_and_a_damaged_one_is_left_apart(gateway, agent):
    await gateway.stop()
    gateway.database_file.unlink()
    hello, thanks = [user("hola")], [user("hola"), assistant("¿Qué tal?"), user("gracias")]
    reported = (("X-Claude-Code-Session-Id", "s1"),)
    previous = [
        ("a", 0, hello, reported),
        ("b", 1, hello, ()),
        ("c", 2, thanks, ()),
        ("d", 30, [*thanks, assistant("De nada"), user("otra cosa")], ()),
        ("e", 200, thanks, reported),
        ("f", 201, [user("dañada")], reported),
    ]
    with closing(create_first_version(gateway.database_file)) as old:
        for name, hours, messages, headers in reversed(previous):
            add_call(
                old,
                name * 40,
                {"messages": messages, "tools": [{"name": "Read"}]},
                a_message(TEXT),
                started_at=START + hours * HOUR,
                request_headers=headers,
            )
        old.execute(
            "DELETE FROM blobs WHERE hash IN (SELECT hash FROM body_blobs WHERE call_id = ?"
            " EXCEPT SELECT hash FROM body_blobs WHERE call_id != ?)",
            ("f" * 40, "f" * 40),
        )
        old.commit()

    await gateway.start()
    talk = Talk(gateway, agent)
    talk.sent = len(previous)
    sessions = await talk.sessions()
    assert [(session["origin"], outline(session)) for session in sessions] == [
        ("reported", [("hola", 1), ("gracias", 1)]),
        ("inferred", [("hola", 1), ("gracias", 1)]),
        ("inferred", [("otra cosa", 1)]),
    ]
    damaged = await gateway.rows("SELECT call_id FROM recording_gaps", 1)
    assert damaged == [{"call_id": "f" * 40}]
    (kept,) = gateway.query(f"SELECT * FROM calls WHERE id = '{'f' * 40}'")
    assert (kept["session_id"], kept["turn_id"], kept["outcome"]) == (None, None, "ok")
