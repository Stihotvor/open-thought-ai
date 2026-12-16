"""Parameterized read queries for the pages. No schema name, explicit columns, no OFFSET."""

from collections.abc import Mapping
from typing import Any

from sqlalchemy import Connection, text

PAGE_SIZE = 50
FETCH = PAGE_SIZE + 1
CUT = 500  # characters shown per turn

SETTINGS_SQL = (
    "SELECT language, voice, system_prompt, volume, retention_days, "
    "memory_retention_days, speech_cap_s, updated_at FROM settings"
)
_ACTIVITY = "coalesce(ended_at, started_at)"
_LIST = f"SELECT id, started_at, ended_at, {_ACTIVITY} AS last_activity FROM conversation"  # nosec B608
_ORDER = f" ORDER BY {_ACTIVITY} DESC, id DESC LIMIT {FETCH}"  # nosec B608
LIST_FIRST_SQL = _LIST + _ORDER
LIST_NEXT_SQL = (
    _LIST
    + f" WHERE ({_ACTIVITY}, id) < (CAST(:ts AS timestamptz), CAST(:id AS uuid))"  # nosec B608
    + _ORDER
)
STALE_DAYS = 30  # docs/data-model.md: tools not seen for 30 days are stale
STORED_TOOLS_SQL = (
    "SELECT s.name AS server, t.name, t.confirm, "
    f"t.seen_at < now() - make_interval(days => {STALE_DAYS}) AS stale "  # nosec B608
    "FROM tool t JOIN mcp_server s ON s.id = t.mcp_server_id "
    "WHERE s.transport <> 'device' ORDER BY s.name, t.name"
)
EXISTS_SQL = "SELECT id FROM conversation WHERE id = CAST(:id AS uuid)"
TURNS_SQL = (
    f"SELECT id, role, left(content, {CUT + 1}) AS content, truncated AS stored_truncated, "
    "created_at FROM turn "  # nosec B608
    f"WHERE conversation_id = CAST(:id AS uuid) AND id > :after ORDER BY id LIMIT {FETCH}"
)

Row = Mapping[Any, Any]


def fetch_settings(conn: Connection) -> Row | None:
    return conn.execute(text(SETTINGS_SQL)).mappings().first()


def list_conversations(conn: Connection, cursor: tuple[str, str] | None) -> list[Row]:
    """One page plus one row (the "has next" flag). The cursor is (ts text, id text)."""
    if cursor is None:
        return list(conn.execute(text(LIST_FIRST_SQL)).mappings().all())
    params = {"ts": cursor[0], "id": cursor[1]}
    return list(conn.execute(text(LIST_NEXT_SQL), params).mappings().all())


def stored_tools(conn: Connection) -> list[Row]:
    return list(conn.execute(text(STORED_TOOLS_SQL)).mappings().all())


def conversation_exists(conn: Connection, conversation_id: str) -> bool:
    row = conn.execute(text(EXISTS_SQL), {"id": conversation_id}).mappings().first()
    return row is not None


def list_turns(conn: Connection, conversation_id: str, after: int) -> list[Row]:
    params = {"id": conversation_id, "after": after}
    return list(conn.execute(text(TURNS_SQL), params).mappings().all())


def ping(conn: Connection) -> None:
    conn.execute(text("SELECT 1"))
