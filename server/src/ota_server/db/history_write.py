"""Write chat history: the rows of `conversation` and `turn` that the History page shows.

Each write is one transaction on one direct connection, as the app role.
"""

from uuid import UUID

import psycopg.errors
from sqlalchemy import Connection, text
from sqlalchemy.exc import IntegrityError

from ota_server.db.engine import connect
from ota_server.db.settings import DbSettings
from ota_server.reply import PlayedTurn

START_SQL = "INSERT INTO conversation DEFAULT VALUES RETURNING id"
TURN_SQL = (
    "INSERT INTO turn (conversation_id, role, content, truncated) "
    "VALUES (:conversation, :role, :content, :truncated)"
)
END_SQL = "UPDATE conversation SET ended_at = now() WHERE id = :conversation"


def _clean(value: str) -> str:
    """Postgres text cannot hold a NUL character."""
    return value.replace("\x00", "")


def _insert(connection: Connection, conversation: UUID | None, turn: PlayedTurn) -> UUID:
    if conversation is None:
        conversation = connection.execute(text(START_SQL)).scalar_one()
    rows = [("user", turn.question, False), ("assistant", turn.reply, turn.truncated)]
    for role, content, truncated in rows:
        connection.execute(
            text(TURN_SQL),
            {
                "conversation": conversation,
                "role": role,
                "content": _clean(content),
                "truncated": truncated,
            },
        )
    connection.commit()
    return conversation


class HistoryStore:
    def __init__(self, settings: DbSettings) -> None:
        self._settings = settings

    def add(self, conversation: UUID | None, turn: PlayedTurn) -> UUID:
        """Store one turn. None starts a conversation. Returns the conversation it is in: a new
        one when the retention job deleted the old one (docs/data-model.md, error 23503)."""
        with connect(self._settings) as connection:
            try:
                return _insert(connection, conversation, turn)
            except IntegrityError as exc:
                if not isinstance(exc.orig, psycopg.errors.ForeignKeyViolation):
                    raise
                connection.rollback()
                return _insert(connection, None, turn)

    def end(self, conversation: UUID) -> None:
        with connect(self._settings) as connection:
            connection.execute(text(END_SQL), {"conversation": conversation})
            connection.commit()
