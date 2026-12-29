"""HistoryStore on a real Postgres, as the app role."""

from uuid import UUID

from sqlalchemy import text

from ota_server.db.engine import connect
from ota_server.db.history_write import HistoryStore
from ota_server.reply import PlayedTurn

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
