"""Web pages T3: the SQL text and parameters, captured with a fake connection."""

from typing import Any, cast

from sqlalchemy import Connection

from ota_server.web import queries


class FakeResult:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows = rows

    def mappings(self) -> "FakeResult":
        return self

    def all(self) -> list[dict[str, Any]]:
        return self.rows

    def first(self) -> dict[str, Any] | None:
        return self.rows[0] if self.rows else None


class FakeConn:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def execute(self, statement: Any, params: dict[str, Any] | None = None) -> FakeResult:
        self.calls.append((str(statement), params or {}))
        return FakeResult([{"id": 1}])


def db(conn: "FakeConn") -> Connection:
    return cast(Connection, conn)


def captured() -> list[str]:
    conn = FakeConn()
    queries.fetch_settings(db(conn))
    queries.list_conversations(db(conn), None)
    queries.list_conversations(
        db(conn),
        ("2026-01-01T00:00:00.000001+00:00", "a" * 8),
    )
    queries.conversation_exists(db(conn), "id")
    queries.list_turns(db(conn), "id", 0)
    return [sql for sql, _ in conn.calls]


def test_sql_shape() -> None:
    for sql in captured():
        upper = sql.upper()
        assert "SELECT *" not in upper
        assert "OFFSET" not in upper
        assert "public." not in sql
        assert "ota_" not in sql


def test_turn_query_does_not_select_tool_calls() -> None:
    conn = FakeConn()
    queries.list_turns(db(conn), "id", 7)
    sql, params = conn.calls[0]
    assert "tool_calls" not in sql
    assert "left(content, 501)" in sql
    assert "LIMIT 51" in sql
    assert params["after"] == 7


def test_list_pages() -> None:
    conn = FakeConn()
    queries.list_conversations(db(conn), None)
    queries.list_conversations(db(conn), ("2026-01-01T00:00:00+00:00", "x"))
    first, second = conn.calls
    assert "WHERE" not in first[0]
    assert "CAST(:ts AS timestamptz)" in second[0]
    assert "CAST(:id AS uuid)" in second[0]
    assert second[1] == {"ts": "2026-01-01T00:00:00+00:00", "id": "x"}
    assert "LIMIT 51" in first[0] and "LIMIT 51" in second[0]
    assert "count" not in first[0].lower()
