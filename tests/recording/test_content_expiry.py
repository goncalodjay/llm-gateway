import json
import sqlite3
import time
from contextlib import closing
from types import SimpleNamespace

import pytest

from llm_gateway.context import read_context
from llm_gateway.pricing.rates_file import RatesFile
from llm_gateway.recording.call import Call, UnredactedExchange
from llm_gateway.recording.cleanup import ContentCleanup
from llm_gateway.recording.recorder import Recorder
from llm_gateway.storage.database import Database
from tests.support.api import Api, noon, opened, save_call
from tests.support.cleanup import clean
from tests.support.gateway import Gateway
from tests.support.previous_version import create_first_version

SYSTEM = [{"type": "text", "text": "Instrucciones compartidas " * 20}]
ONLY_EXPIRED = "zafiro8472915"


def asking(*texts):
    return {"system": SYSTEM, "messages": [{"role": "user", "content": text} for text in texts]}


@pytest.fixture
async def stopped(tmp_path):
    gateway = Gateway(tmp_path, "http://127.0.0.1:1")
    yield gateway
    await gateway.stop()


def saved_and_indexed(database, days_ago, *texts, **options):
    call_id = save_call(
        database, noon(days_ago), 7, request=asking(*texts), text=texts[-1], **options
    )
    database.index_call(call_id)
    return call_id


async def totals(api):
    return [
        await api.get("/summary", period="30d"),
        *[
            {name: session[name] for name in ("id", "call_count", "cost", "tokens", "turn_count")}
            for session in (await api.get("/sessions"))["sessions"]
        ],
    ]


async def test_an_expired_call_loses_its_content_and_keeps_its_metrics(stopped, agent):
    api = Api(stopped, agent)
    with opened(stopped) as database:
        old = saved_and_indexed(
            database, 61, ONLY_EXPIRED, session="a", response={"content": [ONLY_EXPIRED]}
        )
        recent = saved_and_indexed(database, 59, ONLY_EXPIRED[:3], "sigue", session="a")
        other = saved_and_indexed(database, 1, "Hola", session="b")
    await stopped.start()
    before = await totals(api)
    details = await api.get(f"/calls/{old}")
    assert (await api.answer("/search", q=ONLY_EXPIRED))[1]["results"][0]["id"] == old
    await stopped.stop()

    with opened(stopped) as database:
        clean(database)
        assert ONLY_EXPIRED.encode() not in stopped.everything_written()
        assert database.read_body(recent, "request") == asking(ONLY_EXPIRED[:3], "sigue")
        clean(database)
        assert database.read_body(recent, "request") == asking(ONLY_EXPIRED[:3], "sigue")

    await stopped.start()
    assert await totals(api) == before
    expired = await api.get(f"/calls/{old}")
    assert expired["content_expired_at"] is not None
    assert (expired["part_bytes"], expired["context"]) == (None, None)
    changed = ("content_expired_at", "part_bytes", "context")
    assert {k: v for k, v in expired.items() if k not in changed} == {
        k: v for k, v in details.items() if k not in changed
    }
    status, answer = await api.answer(f"/calls/{old}/parts/messages")
    assert (status, answer["error"]["code"]) == (410, "content_expired")
    assert answer["error"]["expired_at"] == expired["content_expired_at"]
    first, second = (await api.get(f"/sessions/{expired['session_id']}"))["turns"]
    assert (first["user_text"], second["user_text"]) == (None, "sigue")
    assert (await api.get("/search", q=ONLY_EXPIRED))["results"] == []
    shared = (await api.get("/search", q="Instrucciones compartidas"))["results"]
    assert [result["id"] for result in shared] == [other, recent]
    assert json.loads((await stopped.show(old)).stdout)["content_expired_at"]
    refused = await stopped.show(old, "--part", "messages")
    assert (refused.returncode, "caducó el" in refused.stderr) == (1, True)


def test_an_interruption_never_leaves_a_live_call_without_its_content(tmp_path):
    texts = [f"{number:02}zafiro" for number in range(24)]

    def fill(file):
        with closing(Database(file)) as database:
            for number, text in enumerate(texts):
                saved_and_indexed(database, 85 - number * 2, "común", text, session=str(number % 3))

    fill(tmp_path / "whole.db")
    with closing(Database(tmp_path / "whole.db")) as database:
        steps = clean(database)
    assert steps > 5
    for cut in range(1, steps):
        file = tmp_path / f"{cut}.db"
        fill(file)
        with closing(Database(file)) as database:
            clean(database, steps=cut)
        with closing(Database(file)) as database:
            reused = saved_and_indexed(database, 0, "común", texts[0], session="0")
            clean(database)
            assert database.read_body(reused, "request") == asking("común", texts[0])
            rows = database._connection.execute(
                "SELECT id, started_at, content_expired_at IS NULL FROM calls ORDER BY started_at"
            ).fetchall()
            for (call_id, started_at, has_content), text in zip(rows, [*texts, texts[0]]):
                assert has_content == (started_at >= time.time() * 1000 - 60 * 86_400_000)
                request = database.read_body(call_id, "request")
                assert request == (asking("común", text) if has_content else None)
            log = file.with_name(f"{file.name}-wal")
            assert texts[1].encode() not in file.read_bytes() + log.read_bytes()


def test_the_cleanup_ends_although_a_new_call_arrives_after_every_step(tmp_path):
    file = tmp_path / "gateway.db"
    with closing(Database(file)) as database:
        saved_and_indexed(database, 61, ONLY_EXPIRED)
        saved_and_indexed(database, 0, "Hola")
        cleanup = ContentCleanup(tmp_path / "config.toml", first_after=0)
        arrived = 0
        while cleanup.seconds_until_due() == 0 and arrived < 100:
            cleanup.advance(database)
            saved_and_indexed(database, 0, f"llamada{arrived}")
            arrived += 1
        assert arrived < 100
        assert database.last_cleanup().finished_at is not None
        assert ONLY_EXPIRED.encode() not in file.read_bytes()


@pytest.mark.parametrize(
    ("settings", "days_ago", "shown"),
    [
        ("[retention]\ncontent_days = 0", (90, 0), "no caduca. Última limpieza: ninguna"),
        ("[retention]\ncontent_days = -1", (90, 0), "debe ser un número de días"),
        ('[retention]\ncontent_days = "60"', (90, 0), "debe ser un número de días"),
        ("retention = 60", (90, 0), "Detenida: retention.content_days no era válido"),
        ("", (200, 90, 89), "comprueba la fecha del sistema"),
    ],
    ids=["never", "negative", "text", "not-a-table", "clock-ahead"],
)
async def test_nothing_is_deleted_without_a_valid_period_and_a_credible_clock(
    stopped, settings, days_ago, shown
):
    stopped.config_file.write_text(f"port = {stopped.port}\n{settings}\n")
    with opened(stopped) as database:
        calls = [saved_and_indexed(database, days, "Hola") for days in days_ago]
        clean(database, stopped.config_file)
        assert all(database.read_body(call, "request") for call in calls)
    status = await stopped.run("status")
    assert shown in status.stdout


def test_a_failed_cleanup_is_noted_and_the_gateway_keeps_recording(tmp_path, caplog):
    file = tmp_path / "gateway.db"
    with closing(Database(file)) as database:
        old = saved_and_indexed(database, 90, "Hola")
        saved_and_indexed(database, 0, "Hola")
        database._connection.execute(
            "CREATE TRIGGER full BEFORE DELETE ON bodies"
            " BEGIN SELECT RAISE(ABORT, 'disco lleno'); END"
        )
    recorder = Recorder(
        file,
        RatesFile(tmp_path / "rates.toml"),
        ContentCleanup(tmp_path / "config.toml", first_after=0),
    )
    recorder.start()
    deadline = time.monotonic() + 10
    while "disco lleno" not in caplog.text and time.monotonic() < deadline:
        time.sleep(0.01)
    call = Call("claude", "inference", "POST", "/v1/messages", [])
    recorder.call_ended(UnredactedExchange(call, [], b"{}", [], b"{}", "complete"))
    recorder.stop()

    assert "No se pudo limpiar el contenido caducado" in caplog.text
    with closing(Database(file)) as database:
        assert database.read_body(call.id, "request") == {}
        assert database.read_body(old, "request") == asking("Hola")
        assert database.last_cleanup().problem == "error"
        database._connection.execute("DROP TRIGGER full")
        clean(database)
        assert (database.read_body(old, "request"), database.last_cleanup().problem) == (None, None)


def test_a_codex_call_that_continues_an_expired_one_shows_what_is_left(tmp_path):
    def item(text):
        return {"type": "message", "role": "user", "content": text}

    with closing(Database(tmp_path / "gateway.db")) as database:
        first = save_call(
            database,
            noon(61),
            agent="codex",
            request={"input": [item("uno")]},
            response={"output": []},
        )
        second = save_call(database, noon(59), agent="codex", request={"input": [item("dos")]})
        save_call(database, noon(0))
        database._connection.execute("UPDATE calls SET response_id = 'r1' WHERE id = ?", (first,))
        database._connection.execute(
            "UPDATE calls SET previous_response_id = 'r1' WHERE id = ?", (second,)
        )
        assert read_context(database, second).request["input"] == [item("uno"), item("dos")]
        clean(database)
        context = read_context(database, second)
        assert (context.request["input"], context.is_complete) == ([item("dos")], False)


def test_a_database_from_before_gives_back_space_and_what_it_had_deleted(
    tmp_path, monkeypatch, caplog
):
    file = tmp_path / "gateway.db"
    with closing(sqlite3.connect(file)) as empty:
        empty.execute("PRAGMA auto_vacuum = INCREMENTAL")
        empty.execute("VACUUM")
    connection = create_first_version(file)
    connection.execute("CREATE TABLE old (text TEXT)")
    connection.executemany("INSERT INTO old VALUES (?)", [(ONLY_EXPIRED * 50,)] * 200)
    connection.commit()
    connection.execute("DROP TABLE old")
    connection.close()
    with monkeypatch.context() as full_disk:
        full_disk.setattr("shutil.disk_usage", lambda folder: SimpleNamespace(free=0))
        Database(file).close()
    assert "No hay espacio para compactar la base" in caplog.text
    assert ONLY_EXPIRED.encode() in file.read_bytes()
    with closing(Database(file)) as database:
        assert ONLY_EXPIRED.encode() not in file.read_bytes()
        saved_and_indexed(database, 90, "x" * 10, *(f"{n} relleno" * 200 for n in range(300)))
        saved_and_indexed(database, 0, "Hola")
        database.empty_write_ahead_log()
        full = file.stat().st_size
        clean(database)
        assert file.stat().st_size < full / 2
