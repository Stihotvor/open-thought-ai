"""Pre-migration dump on a real Postgres: runs once on a non-empty schema, not on an empty one."""

from pathlib import Path

import pytest
from pg_support import Instance
from pydantic import SecretStr
from sqlalchemy import Engine, text

from ota_server.db.backup import PRE_MIGRATION, dump_schema
from ota_server.db.lock import LOCK_APP_KEY
from ota_server.db.migrate import migrate
from ota_server.db.names import schema_name
from ota_server.db.settings import DbSettings

pytestmark = pytest.mark.usefixtures("pg_tools")

LOCK_STATE = text(
    "SELECT a.state FROM pg_locks l JOIN pg_stat_activity a ON a.pid = l.pid"
    " WHERE l.locktype = 'advisory' AND l.granted AND l.classid::bigint = :app"
    " AND l.objid::bigint = (hashtext(:schema)::bigint & 4294967295)"
    " AND a.pid <> pg_backend_pid()"
)


class Spy:
    """dump_fn that records calls and the state of the lock connection during the dump."""

    def __init__(self, engine: Engine, device_id: str) -> None:
        self.engine, self.schema = engine, schema_name(device_id)
        self.calls = 0
        self.states: list[str] = []

    def __call__(self, url: SecretStr, device_id: str, backup_dir: Path) -> object:
        self.calls += 1
        with self.engine.connect() as conn:
            rows = conn.execute(LOCK_STATE, {"app": LOCK_APP_KEY, "schema": self.schema})
            self.states = [row[0] for row in rows]
        return dump_schema(url, device_id, backup_dir, kind=PRE_MIGRATION, keep=3)


def test_non_empty_schema_is_dumped_once_with_an_idle_lock_connection(
    instance: Instance, admin_engine: Engine, tmp_path: Path
) -> None:
    spy = Spy(admin_engine, instance.device_id)
    cfg = DbSettings(
        device_id=instance.device_id,
        database_url=SecretStr(instance.owner_url),
        backup_dir=tmp_path,
    )
    migrate(cfg, dump_fn=spy)
    assert spy.calls == 1
    assert spy.states == ["idle"]  # not "idle in transaction"
    assert len([p for p in tmp_path.iterdir() if f".{PRE_MIGRATION}." in p.name]) == 1


def test_empty_schema_is_not_dumped(
    settings: DbSettings, admin_engine: Engine, tmp_path: Path
) -> None:
    spy = Spy(admin_engine, settings.device_id)
    cfg = settings.model_copy(update={"backup_dir": tmp_path})
    migrate(cfg, dump_fn=spy)  # first run: the schema is new and has no tables
    assert spy.calls == 0
    assert [p for p in tmp_path.iterdir() if p.name.endswith(".dump")] == []
