"""DELETE_STALE_TOOL_SQL through the app role on a migrated database."""

from sqlalchemy import Engine, text

from ota_server.db.engine import connect
from ota_server.db.registry_sync import ServerRecord, ToolRecord, sync_registry
from ota_server.web import queries

from .pg_support import AppInstance


def tool_id(engine: Engine, inst: AppInstance, name: str) -> str:
    with engine.connect() as conn:
        sql = f"SELECT id FROM {inst.schema}.tool WHERE name = :n"
        return str(conn.execute(text(sql), {"n": name}).scalar_one())


def age(engine: Engine, inst: AppInstance, name: str, days: int) -> None:
    with engine.begin() as conn:
        sql = (
            f"UPDATE {inst.schema}.tool "
            "SET seen_at = now() - make_interval(days => :d) WHERE name = :n"
        )
        conn.execute(text(sql), {"d": days, "n": name})


def count(engine: Engine, inst: AppInstance) -> int:
    with engine.connect() as conn:
        return int(conn.execute(text(f"SELECT count(*) FROM {inst.schema}.tool")).scalar_one())


def test_delete_only_old_non_device_tools(admin_engine: Engine, app_instance: AppInstance) -> None:
    inst = app_instance
    sync_registry(
        inst.app, [ServerRecord("web", "http", (ToolRecord("old", "h"), ToolRecord("new", "h")))]
    )
    age(admin_engine, inst, "old", 31)
    age(admin_engine, inst, "new", 5)
    old, new = tool_id(admin_engine, inst, "old"), tool_id(admin_engine, inst, "new")
    with admin_engine.begin() as conn:  # a stale tool on the device server row
        conn.execute(
            text(
                f"INSERT INTO {inst.schema}.tool (mcp_server_id, name, schema_hash, seen_at) "
                f"SELECT id, 'dev', 'h', now() - interval '90 days' FROM {inst.schema}.mcp_server "
                "WHERE transport = 'device'"
            )
        )
    dev = tool_id(admin_engine, inst, "dev")
    conn = connect(inst.app)
    try:
        assert queries.delete_stale_tool(conn, new) is False
        assert queries.delete_stale_tool(conn, dev) is False
        assert queries.tool_names(conn, old) == ("web", "old")
        assert queries.delete_stale_tool(conn, old) is True
        assert queries.delete_stale_tool(conn, old) is False
        conn.commit()
    finally:
        conn.close()
    assert count(admin_engine, inst) == 2
