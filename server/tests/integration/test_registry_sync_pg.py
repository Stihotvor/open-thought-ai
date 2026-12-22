"""sync_registry as the app role (DML only) against a real Postgres: upsert, hash change, stale."""

from collections.abc import Callable

import pytest
from sqlalchemy import Engine, text

from ota_server.db.registry_sync import ServerRecord, ToolRecord, sync_registry
from ota_server.web import queries

from .pg_support import AppInstance


@pytest.fixture
def inst(app_instance: AppInstance) -> AppInstance:
    return app_instance


Urls = Callable[[str, str], str]


def rows(engine: Engine, inst: AppInstance, sql: str) -> list[tuple[object, ...]]:
    with engine.connect() as conn:
        return [tuple(r) for r in conn.execute(text(sql.replace("{s}", inst.schema))).all()]


def servers(*hashes: str, transport: str = "http") -> list[ServerRecord]:
    tools = tuple(ToolRecord(f"t{i}", h) for i, h in enumerate(hashes))
    return [ServerRecord("web", transport, tools)]


@pytest.mark.parametrize(
    ("config", "stored"), [("http", "streamable_http"), ("sse", "sse"), ("stdio", "stdio")]
)
def test_server_row_per_transport(
    admin_engine: Engine, inst: AppInstance, config: str, stored: str
) -> None:
    sync_registry(inst.app, servers("h", transport=config))
    got = rows(
        admin_engine, inst, "SELECT transport, url, enabled FROM {s}.mcp_server WHERE name='web'"
    )
    assert got == [(stored, "", True)]


def test_new_tool_is_off_and_needs_confirm(admin_engine: Engine, inst: AppInstance) -> None:
    assert sync_registry(inst.app, servers("h0", "h1")) == 2
    got = rows(
        admin_engine, inst, "SELECT name, enabled, confirm, approved_at FROM {s}.tool ORDER BY name"
    )
    assert got == [("t0", False, True, None), ("t1", False, True, None)]


def test_second_sync_keeps_rows_and_updates_seen_at(
    admin_engine: Engine, inst: AppInstance
) -> None:
    sync_registry(inst.app, servers("h"))
    with admin_engine.connect() as conn:
        conn.execute(
            text(
                f"UPDATE {inst.schema}.tool SET seen_at = now() - interval '40 days', "
                "enabled = true, approved_at = now()"
            )
        )
    sync_registry(inst.app, servers("h"))
    got = rows(
        admin_engine,
        inst,
        "SELECT count(*), bool_and(enabled), bool_and(approved_at IS NOT NULL), "
        "bool_and(seen_at > now() - interval '1 minute') FROM {s}.tool",
    )
    assert got == [(1, True, True, True)]


def test_changed_hash_switches_the_tool_off(admin_engine: Engine, inst: AppInstance) -> None:
    sync_registry(inst.app, servers("old"))
    with admin_engine.connect() as conn:
        conn.execute(text(f"UPDATE {inst.schema}.tool SET enabled = true, approved_at = now()"))
    sync_registry(inst.app, servers("new"))
    got = rows(admin_engine, inst, "SELECT schema_hash, enabled, approved_at FROM {s}.tool")
    assert got == [("new", False, None)]


def test_device_row_is_untouched(admin_engine: Engine, inst: AppInstance) -> None:
    sync_registry(inst.app, [ServerRecord("device", "stdio", (ToolRecord("x", "h"),))])
    got = rows(admin_engine, inst, "SELECT transport, url FROM {s}.mcp_server")
    assert got == [("device", None)]


def test_stale_query_after_30_days(admin_engine: Engine, inst: AppInstance) -> None:
    sync_registry(inst.app, servers("a", "b"))
    with admin_engine.connect() as conn:
        conn.execute(
            text(
                f"UPDATE {inst.schema}.tool SET seen_at = now() - interval '31 days' "
                "WHERE name = 't0'"
            )
        )
        conn.execute(
            text(
                f"UPDATE {inst.schema}.tool SET seen_at = now() - interval '29 days' "
                "WHERE name = 't1'"
            )
        )
    from ota_server.db.engine import connect

    with connect(inst.app) as app_conn:
        got = [(r["name"], r["stale"]) for r in queries.stored_tools(app_conn)]
    assert got == [("t0", True), ("t1", False)]
