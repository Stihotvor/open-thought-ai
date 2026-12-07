"""Migration 0005: the audit_purge event and the tracing purge function (SQL text only)."""

import importlib.util
from pathlib import Path
from typing import Any

from ota_server.db.engine import PACKAGE_DIR


def load_migration() -> Any:
    path = Path(PACKAGE_DIR) / "migrations" / "versions" / "0005_audit_purge_trace.py"
    spec = importlib.util.spec_from_file_location("migration_0005", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_revision_chain() -> None:
    module = load_migration()
    assert (module.revision, module.down_revision) == ("0005", "0004")


def test_upgrade_replaces_the_check_and_the_function() -> None:
    up = load_migration().UPGRADE_STATEMENTS
    assert len(up) == 3
    assert "DROP CONSTRAINT ck_admin_audit_event" in up[0]
    assert "'audit_purge'" in up[1] and "'csrf_rejected'" in up[1]
    assert "CREATE OR REPLACE FUNCTION" in up[2]
    assert "INSERT INTO %1$I.admin_audit" in up[2]
    assert "'audit_purge'" in up[2]
