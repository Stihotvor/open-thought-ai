"""HistoryStore on a real Postgres, as the app role."""

from uuid import UUID

from sqlalchemy import text

from ota_server.db.engine import connect
from ota_server.db.history_write import HistoryStore
from ota_server.db.migrate import migrate
from ota_server.db.retention import run_retention
from ota_server.hub.types import ToolResult
from ota_server.reply import PlayedTurn
from ota_server.web import queries

from .pg_support import AppInstance, owner_exec


def turns(instance: AppInstance, conversation: UUID) -> list[tuple[str, str, bool]]:
    sql = "SELECT role, content, truncated FROM turn WHERE conversation_id = :c ORDER BY id"
    with connect(instance.app) as connection:
        rows = connection.execute(text(sql), {"c": conversation}).all()
    return [(row[0], row[1], row[2]) for row in rows]


def test_a_turn_after_the_conversation_was_deleted_starts_a_new_one(
    app_instance: AppInstance,
) -> None:
    store = HistoryStore(app_instance.app)
    first = store.add(None, PlayedTurn("one", "1", False))
    assert store.add(first, PlayedTurn("two", "2", True)) == first
    assert len(turns(app_instance, first)) == 4
    owner_exec(app_instance, f"DELETE FROM {app_instance.schema}.conversation")
    second = store.add(first, PlayedTurn("thr\x00ee", "3", False))
    assert second != first
    assert turns(app_instance, second) == [("user", "three", False), ("assistant", "3", False)]


FAILED = PlayedTurn("Lights on.", "", False, error="llm_failed", tools=(ToolResult("a__b", "ok"),))


def test_the_values_of_a_turn_are_on_its_assistant_row(app_instance: AppInstance) -> None:
    store = HistoryStore(app_instance.app)
    tools = (ToolResult("a__b", "ok"), ToolResult("bad\x00name", "unknown_tool"))
    answered = PlayedTurn("q", "Done.", False, latency_ms=900, model="m1", tools=tools)
    conversation = store.add(store.add(None, answered), FAILED)
    with connect(app_instance.app) as connection:
        rows = queries.list_turns(connection, str(conversation), 0)
    keys = ("role", "content", "error_code", "latency_ms", "provider_model", "tool_calls")
    called = {"name": "a__b", "result": "ok"}
    assert [tuple(row[key] for key in keys) for row in rows] == [
        ("user", "q", None, None, None, None),
        (
            "assistant",
            "Done.",
            None,
            900,
            "m1",
            [called, {"name": "badname", "result": "unknown_tool"}],
        ),
        ("user", "Lights on.", None, None, None, None),
        ("assistant", "", "llm_failed", None, None, [called]),
    ]


def test_retention_deletes_a_failed_turn(app_instance: AppInstance) -> None:
    conversation = HistoryStore(app_instance.app).add(None, FAILED)
    old = "started_at = now() - interval '200 days'"
    owner_exec(app_instance, f"UPDATE {app_instance.schema}.conversation SET {old}")
    assert run_retention(app_instance.app).deleted == 1
    assert turns(app_instance, conversation) == []


def test_the_error_code_column_goes_and_comes_back(app_instance: AppInstance) -> None:
    store = HistoryStore(app_instance.app)
    conversation = store.add(None, FAILED)
    migrate(app_instance.owner, downgrade=True, allow_downgrade=True, downgrade_target="0008")
    assert len(turns(app_instance, conversation)) == 2
    migrate(app_instance.owner)
    assert store.add(conversation, FAILED) == conversation
