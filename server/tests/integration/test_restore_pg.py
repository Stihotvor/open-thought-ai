"""Restore check and recovery path against a real server: guards, end to end, ota-db-setup."""

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from pg_support import (
    SEED_COUNTS,
    Instance,
    pg_connect,
    run_recovery_restore,
    with_database,
)
from pydantic import SecretStr
from sqlalchemy.engine import make_url

from ota_server.db import restore_check
from ota_server.db.backup import NIGHTLY, dump_schema
from ota_server.db.backup_settings import BackupSettings
from ota_server.db.restore_check import (
    MSG_EXISTS,
    MSG_NO_DUMP,
    RestoreError,
    run_restore_check,
)
from ota_server.db.setup import setup_instance

pytestmark = pytest.mark.usefixtures("pg_tools")


def scratch_names(scratch_admin_url: str) -> set[str]:
    with pg_connect(scratch_admin_url, autocommit=True) as connection:
        rows = connection.execute(
            "SELECT datname FROM pg_database WHERE datname LIKE 'ota\\_scratch\\_%'"
        ).fetchall()
    return {row[0] for row in rows}


def settings_for(instance: Instance, scratch_admin_url: str, source_url: str) -> BackupSettings:
    return BackupSettings(
        device_id=instance.device_id,
        database_url=SecretStr(source_url),
        scratch_admin_url=SecretStr(scratch_admin_url),
        qdrant_url=None,
    )


@pytest.fixture
def source_url(instance: Instance) -> str:
    """The source database is the app URL. The scratch server may be the same server."""
    return instance.app_url


@pytest.fixture
def dump(instance: Instance, tmp_path: Path) -> Path:
    return dump_schema(SecretStr(instance.app_url), instance.device_id, tmp_path, NIGHTLY, 7)


def test_restore_check_end_to_end(
    instance: Instance, scratch_admin_url: str, source_url: str, dump: Path
) -> None:
    before = scratch_names(scratch_admin_url)
    counts = run_restore_check(settings_for(instance, scratch_admin_url, source_url), dump)
    assert counts == {**SEED_COUNTS, "alembic_version": 1}
    assert scratch_names(scratch_admin_url) == before  # it dropped only what it created


def test_refuses_a_missing_dump(instance: Instance, scratch_admin_url: str, tmp_path: Path) -> None:
    cfg = settings_for(instance, scratch_admin_url, scratch_admin_url)
    with pytest.raises(RestoreError, match=MSG_NO_DUMP):
        run_restore_check(cfg, tmp_path / "missing.dump")


def test_refuses_an_existing_target_and_keeps_it(
    instance: Instance,
    scratch_admin_url: str,
    source_url: str,
    scratch_db: Callable[[], str],
    dump: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    existing = scratch_db()
    name = str(make_url(existing).database)
    with pg_connect(existing) as connection:
        connection.execute("CREATE TABLE keepme (id int)")
        connection.commit()
    monkeypatch.setattr(restore_check, "scratch_database_name", lambda: name)
    with pytest.raises(RestoreError, match=MSG_EXISTS):
        run_restore_check(settings_for(instance, scratch_admin_url, source_url), dump)
    with pg_connect(existing) as connection:  # the database and its table survived
        assert connection.execute("SELECT count(*) FROM keepme").fetchone()[0] == 0  # type: ignore[index]


def test_recovery_path_with_ota_db_setup(
    instance: Instance, scratch_db: Callable[[], str], dump: Path
) -> None:
    """Guide, "Restore for real": setup on a new database, restore as admin with SET ROLE owner."""
    target = scratch_db()
    database = str(make_url(target).database)
    setup_instance(instance.setup_settings(target))
    done = run_recovery_restore(target, dump, instance.device_id)
    assert done.returncode == 0, done.stderr.decode()[:300]
    with pg_connect(with_database(instance.app_url, database)) as app:
        run_dml(app)
    with pg_connect(with_database(instance.owner_url, database)) as owner:
        owner.execute(f"ALTER TABLE ota_{instance.device_id}.turn ADD COLUMN recovery_probe int")
        owner.commit()


def run_dml(app: Any) -> None:
    """INSERT, SELECT, UPDATE and DELETE on the five tables as the app role."""
    for table in SEED_COUNTS:
        assert app.execute(f"SELECT count(*) FROM {table}").fetchone()[0] >= 1
    conv = app.execute("INSERT INTO conversation DEFAULT VALUES RETURNING id").fetchone()[0]
    app.execute(
        "INSERT INTO turn (conversation_id, role, content) VALUES (%s, 'user', 'x')", (conv,)
    )
    app.execute("UPDATE settings SET volume = 61")
    server = app.execute(
        "INSERT INTO mcp_server (name, transport, url) VALUES ('t2', 'sse', 'http://e.invalid/')"
        " RETURNING id"
    ).fetchone()[0]
    app.execute(
        "INSERT INTO tool (mcp_server_id, name, schema_hash) VALUES (%s, 'n', 'h')", (server,)
    )
    app.execute("UPDATE tool SET enabled = true WHERE name = 'n'")
    app.execute("DELETE FROM tool WHERE name = 'n'")
    app.execute("DELETE FROM mcp_server WHERE id = %s", (server,))
    app.execute("DELETE FROM conversation WHERE id = %s", (conv,))
    app.commit()
