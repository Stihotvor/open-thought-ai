"""0007: the audit event history_deleted against a real Postgres 16."""

import pytest
from sqlalchemy.exc import DBAPIError, IntegrityError

from ota_server.db.migrate import migrate

from .pg_support import AppInstance, owner_exec


def test_the_event_is_accepted_and_blocks_a_downgrade(app_instance: AppInstance) -> None:
    table = f"{app_instance.schema}.admin_audit"
    insert = f"INSERT INTO {table} (event) VALUES ('history_deleted')"
    owner_exec(app_instance, insert)
    with pytest.raises(DBAPIError, match="downgrade refused"):
        migrate(app_instance.owner, downgrade=True, allow_downgrade=True, downgrade_target="0006")
    owner_exec(app_instance, f"DELETE FROM {table}")
    migrate(app_instance.owner, downgrade=True, allow_downgrade=True, downgrade_target="0006")
    with pytest.raises(IntegrityError, match="ck_admin_audit_event"):
        owner_exec(app_instance, insert)
    owner_exec(app_instance, f"INSERT INTO {table} (event) VALUES ('admin_unlocked')")
    migrate(app_instance.owner)
    owner_exec(app_instance, insert)
