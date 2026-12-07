"""Migration 0004: the retention setting and the purge function (SQL text only)."""

import importlib.util
from pathlib import Path
from typing import Any

from ota_server.db.engine import PACKAGE_DIR


def load_migration() -> Any:
    path = Path(PACKAGE_DIR) / "migrations" / "versions" / "0004_audit_retention.py"
    spec = importlib.util.spec_from_file_location("migration_0004", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_revision_chain() -> None:
    module = load_migration()
    assert (module.revision, module.down_revision) == ("0004", "0003")


def test_upgrade_statement_order() -> None:
    module = load_migration()
    up = module.UPGRADE_STATEMENTS
    assert len(up) == 5
    assert "ADD COLUMN audit_retention_days integer NOT NULL DEFAULT 365" in up[0]
    assert "ADD CONSTRAINT ck_settings_audit_retention_days" in up[1]
    assert up[2] == module.CREATE_FUNCTION
    assert up[3].startswith("REVOKE ALL ON FUNCTION purge_admin_audit(integer, boolean)")
    assert "FROM PUBLIC" in up[3]
    assert up[4] == module.GRANT_APP


def test_downgrade_statement_order() -> None:
    module = load_migration()
    down = module.DOWNGRADE_STATEMENTS
    assert len(down) == 2
    assert down[0] == "DROP FUNCTION IF EXISTS purge_admin_audit(integer, boolean)"
    assert "DROP COLUMN IF EXISTS audit_retention_days" in down[1]


def test_function_sql_pins_search_path_and_floor() -> None:
    sql = load_migration().CREATE_FUNCTION
    for fragment in (
        "SECURITY DEFINER",
        "pg_temp",
        "greatest(v_days, 30)",
        "LIMIT 100000",
        "SKIP LOCKED",
        "GET DIAGNOSTICS",
        "%1$I",
    ):
        assert fragment in sql
    assert "::" not in sql


def test_check_range_30_to_3650() -> None:
    sql = load_migration().UPGRADE_STATEMENTS[1]
    assert "CHECK (audit_retention_days BETWEEN 30 AND 3650)" in sql


def test_grant_is_guarded_by_pg_roles() -> None:
    sql = load_migration().GRANT_APP
    assert "FROM pg_roles WHERE rolname = app_role" in sql
    assert "GRANT EXECUTE ON FUNCTION purge_admin_audit(integer, boolean) TO %I" in sql
