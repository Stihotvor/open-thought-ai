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
    "SELECT t.id, s.name AS server, t.name, t.confirm, "
    f"t.seen_at < now() - make_interval(days => {STALE_DAYS}) AS stale "  # nosec B608
    "FROM tool t JOIN mcp_server s ON s.id = t.mcp_server_id "
    "WHERE s.transport <> 'device' ORDER BY s.name, t.name"
)
# Server-side stale check: the age is decided here, never by the form. The device row is no target.
DELETE_STALE_TOOL_SQL = (
    "DELETE FROM tool WHERE id = CAST(:id AS uuid) "
    f"AND seen_at < now() - make_interval(days => {STALE_DAYS}) "  # nosec B608
    "AND mcp_server_id IN (SELECT id FROM mcp_server WHERE transport <> 'device') "
    "RETURNING id"
)
TOOL_NAME_SQL = (
    "SELECT s.name AS server, t.name FROM tool t JOIN mcp_server s ON s.id = t.mcp_server_id "
    "WHERE t.id = CAST(:id AS uuid)"
)
# Turns go by cascade. The app role has no TRUNCATE right, and a DELETE needs no new one.
DELETE_HISTORY_SQL = "DELETE FROM conversation"
DELETE_HISTORY_TIMEOUT_SQL = "SET LOCAL statement_timeout = '30s'"  # years of turns fit in this
EXISTS_SQL = "SELECT id FROM conversation WHERE id = CAST(:id AS uuid)"
TURNS_SQL = (
    f"SELECT id, role, left(content, {CUT + 1}) AS content, truncated AS stored_truncated, "
    "created_at, error_code, latency_ms, provider_model, tool_calls FROM turn "  # nosec B608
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


def delete_stale_tool(conn: Connection, tool_id: str) -> bool:
    """Delete one stored tool if it was not seen for STALE_DAYS. True when a row was deleted."""
    row = conn.execute(text(DELETE_STALE_TOOL_SQL), {"id": tool_id}).first()
    return row is not None


def tool_names(conn: Connection, tool_id: str) -> tuple[str, str] | None:
    """The (server, tool) names of a stored tool, for the liveness check."""
    row = conn.execute(text(TOOL_NAME_SQL), {"id": tool_id}).mappings().first()
    return None if row is None else (row["server"], row["name"])


def conversation_exists(conn: Connection, conversation_id: str) -> bool:
    row = conn.execute(text(EXISTS_SQL), {"id": conversation_id}).mappings().first()
    return row is not None


def delete_history(conn: Connection) -> int:
    """Delete every conversation with its turns. Returns the number of conversations."""
    conn.execute(text(DELETE_HISTORY_TIMEOUT_SQL))
    return int(conn.execute(text(DELETE_HISTORY_SQL)).rowcount)


def list_turns(conn: Connection, conversation_id: str, after: int) -> list[Row]:
    params = {"id": conversation_id, "after": after}
    return list(conn.execute(text(TURNS_SQL), params).mappings().all())


def ping(conn: Connection) -> None:
    conn.execute(text("SELECT 1"))
