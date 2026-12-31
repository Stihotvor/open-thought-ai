"""Write chat history: the rows of `conversation` and `turn` that the History page shows.

Each write is one transaction on one direct connection, as the app role.
"""

import json
from uuid import UUID

import psycopg.errors
from sqlalchemy import Connection, text
from sqlalchemy.exc import IntegrityError

from ota_server.db.engine import connect
from ota_server.db.settings import DbSettings
from ota_server.reply import PlayedTurn

START_SQL = "INSERT INTO conversation DEFAULT VALUES RETURNING id"
TURN_SQL = (
    "INSERT INTO turn (conversation_id, role, content, truncated, error_code, latency_ms, "
    "provider_model, tool_calls) VALUES (:conversation, :role, :content, :truncated, :error, "
    ":latency_ms, :model, CAST(:tools AS jsonb))"
)
END_SQL = "UPDATE conversation SET ended_at = now() WHERE id = :conversation"


def _clean(value: str) -> str:
    """Postgres text cannot hold a NUL character."""
    return value.replace("\x00", "")


def _tools(turn: PlayedTurn) -> str | None:
    """Names and result words as JSON. Never the text that a tool returned."""
    calls = [{"name": _clean(tool.name), "result": tool.result} for tool in turn.tools]
    return json.dumps(calls) if calls else None


def _rows(turn: PlayedTurn) -> list[dict[str, object]]:
    """The user row and the assistant row. Only the assistant row has the turn values."""
    values = {
        "error": turn.error,
        "latency_ms": turn.latency_ms,
        "model": turn.model,
        "tools": _tools(turn),
    }
    question = {"role": "user", "content": _clean(turn.question), "truncated": False}
    reply = {"role": "assistant", "content": _clean(turn.reply), "truncated": turn.truncated}
    return [{**question, **dict.fromkeys(values)}, {**reply, **values}]


def _insert(connection: Connection, conversation: UUID | None, turn: PlayedTurn) -> UUID:
    if conversation is None:
        conversation = connection.execute(text(START_SQL)).scalar_one()
    for row in _rows(turn):
        connection.execute(text(TURN_SQL), {"conversation": conversation, **row})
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
