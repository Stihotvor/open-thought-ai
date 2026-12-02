"""0002_conversation_index_swap against a real Postgres: swap, restore, repeat."""

import importlib.util
from pathlib import Path
from types import ModuleType

from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, text

from ota_server.db.engine import PACKAGE_DIR
from ota_server.db.migrate import migrate
from ota_server.db.names import quoted_schema_name, schema_name
from ota_server.db.settings import DbSettings

OLD = "ix_conversation_last_activity"
NEW = "ix_conversation_last_activity_id"


def to_0001(config: Config, revision: str) -> None:
    command.upgrade(config, "0001")


def valid_state(engine: Engine, settings: DbSettings, name: str) -> bool | None:
    """None when the index does not exist, else its indisvalid."""
    query = text(
        "SELECT i.indisvalid FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid "
        "JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname = :s AND c.relname = :n"
    )
    with engine.connect() as conn:
        row = conn.execute(query, {"s": schema_name(settings.device_id), "n": name}).first()
    return None if row is None else bool(row[0])


def load_migration() -> ModuleType:
    path = Path(PACKAGE_DIR) / "migrations" / "versions" / "0002_conversation_index_swap.py"
    spec = importlib.util.spec_from_file_location("migration_0002", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_upgrade_swaps_the_index(settings: DbSettings, admin_engine: Engine) -> None:
    migrate(settings, upgrade_fn=to_0001)
    assert valid_state(admin_engine, settings, OLD) is True
    assert valid_state(admin_engine, settings, NEW) is None
    migrate(settings)
    assert valid_state(admin_engine, settings, NEW) is True
    assert valid_state(admin_engine, settings, OLD) is None


def test_downgrade_restores_the_old_index(settings: DbSettings, admin_engine: Engine) -> None:
    migrate(settings)
    migrate(settings, downgrade=True, allow_downgrade=True, downgrade_target="0001")
    assert valid_state(admin_engine, settings, OLD) is True
    assert valid_state(admin_engine, settings, NEW) is None


def test_upgrade_sql_is_repeatable(settings: DbSettings, admin_engine: Engine) -> None:
    migrate(settings)
    schema = quoted_schema_name(settings.device_id).as_string()
    with admin_engine.connect() as conn:
        conn.execute(text(f"SET search_path TO {schema}"))
        for statement in load_migration().UPGRADE_STATEMENTS:
            conn.execute(text(statement))
    assert valid_state(admin_engine, settings, NEW) is True
    assert valid_state(admin_engine, settings, OLD) is None
