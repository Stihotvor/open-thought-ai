"""sync_registry as the app role (DML only) against a real Postgres: upsert, hash change, stale."""

import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass

import pytest
from pydantic import SecretStr
from sqlalchemy import Engine, text

from ota_server.db.migrate import migrate
from ota_server.db.names import quoted_schema_name
from ota_server.db.registry_sync import ServerRecord, ToolRecord, sync_registry
from ota_server.db.settings import DbSettings
from ota_server.db.setup import setup_instance
from ota_server.db.setup_settings import SetupSettings
from ota_server.web import queries

Urls = Callable[[str, str], str]


@dataclass
class Instance:
    app: DbSettings
    schema: str


def _drop_roles(engine: Engine, device_id: str) -> None:
    with engine.connect() as conn:
        for kind in ("app", "owner"):
            role = f"ota_{device_id}_{kind}"
            if conn.execute(text("SELECT 1 FROM pg_roles WHERE rolname = :r"), {"r": role}).first():
                conn.execute(text(f'DROP OWNED BY "{role}" CASCADE'))
                conn.execute(text(f'DROP ROLE "{role}"'))


@pytest.fixture
def inst(
    admin_url: str, admin_engine: Engine, device_id: str, role_url: Urls
) -> Iterator[Instance]:
    owner_pw, app_pw = uuid.uuid4().hex, uuid.uuid4().hex
    cfg = SetupSettings(
        device_id=device_id,
        admin_database_url=SecretStr(admin_url),
        owner_db_password=SecretStr(owner_pw),
        app_db_password=SecretStr(app_pw),
    )
    try:
        setup_instance(cfg)
        owner_url = role_url(f"ota_{device_id}_owner", owner_pw)
        migrate(DbSettings(device_id=device_id, database_url=owner_url))  # type: ignore[arg-type]
        app_url = role_url(f"ota_{device_id}_app", app_pw)
        app = DbSettings(device_id=device_id, database_url=app_url)  # type: ignore[arg-type]
        yield Instance(app, quoted_schema_name(device_id).as_string())
    finally:
        _drop_roles(admin_engine, device_id)


def rows(engine: Engine, inst: Instance, sql: str) -> list[tuple[object, ...]]:
    with engine.connect() as conn:
        return [tuple(r) for r in conn.execute(text(sql.replace("{s}", inst.schema))).all()]


def servers(*hashes: str, transport: str = "http") -> list[ServerRecord]:
    tools = tuple(ToolRecord(f"t{i}", h) for i, h in enumerate(hashes))
    return [ServerRecord("web", transport, tools)]


@pytest.mark.parametrize(
    ("config", "stored"), [("http", "streamable_http"), ("sse", "sse"), ("stdio", "stdio")]
)
def test_server_row_per_transport(
    admin_engine: Engine, inst: Instance, config: str, stored: str
) -> None:
    sync_registry(inst.app, servers("h", transport=config))
    got = rows(
        admin_engine, inst, "SELECT transport, url, enabled FROM {s}.mcp_server WHERE name='web'"
    )
    assert got == [(stored, "", True)]


def test_new_tool_is_off_and_needs_confirm(admin_engine: Engine, inst: Instance) -> None:
    assert sync_registry(inst.app, servers("h0", "h1")) == 2
    got = rows(
        admin_engine, inst, "SELECT name, enabled, confirm, approved_at FROM {s}.tool ORDER BY name"
    )
    assert got == [("t0", False, True, None), ("t1", False, True, None)]


def test_second_sync_keeps_rows_and_updates_seen_at(admin_engine: Engine, inst: Instance) -> None:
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


def test_changed_hash_switches_the_tool_off(admin_engine: Engine, inst: Instance) -> None:
    sync_registry(inst.app, servers("old"))
    with admin_engine.connect() as conn:
        conn.execute(text(f"UPDATE {inst.schema}.tool SET enabled = true, approved_at = now()"))
    sync_registry(inst.app, servers("new"))
    got = rows(admin_engine, inst, "SELECT schema_hash, enabled, approved_at FROM {s}.tool")
    assert got == [("new", False, None)]


def test_device_row_is_untouched(admin_engine: Engine, inst: Instance) -> None:
    sync_registry(inst.app, [ServerRecord("device", "stdio", (ToolRecord("x", "h"),))])
    got = rows(admin_engine, inst, "SELECT transport, url FROM {s}.mcp_server")
    assert got == [("device", None)]


def test_stale_query_after_30_days(admin_engine: Engine, inst: Instance) -> None:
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
